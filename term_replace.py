"""Sentence-scoped terminology replacement.

The same translated term does not have to be revised everywhere in a handout.
The teacher ticks the **source** sentences whose translations should use the
new wording this round and supplies an old term / new term.  The preview then
lists every distinct **target** sentence that

* is in a direct ``pair`` correspondence with at least one ticked source, and
* literally contains the old term.

Each target is listed at most once even when several of its paired sources are
ticked.  The preview text is the literal result of replacing **all**
occurrences of the old term (plain ``str.replace``, no regex).

A candidate target that is also directly paired with an *unticked* source is
shared with a sentence outside this round: editing it would silently change
the translation shown for that unticked source.  Such candidates are reported
with the unticked sources and are not selectable.

The save step is optimistic and batch-scoped.  The preview carries a snapshot
of every selectable candidate's baseline text and its exact direct-pair set.
At save time only the chosen targets are re-checked against the live database
(and against the ticked-source set).  If any chosen target was deleted or its
text / correspondences drifted from the preview, the caller marks those
sentences and rejects the whole batch; nothing is written.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping, Sequence

from markupsafe import Markup, escape


class ReplacePlanError(ValueError):
    """The replacement request or its preview snapshot is invalid."""


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def normalize_words(old_word: str | None, new_word: str | None) -> tuple[str, str]:
    """Strip the two terms and enforce the basic wording constraints."""
    old = (old_word or "").strip()
    new = (new_word or "").strip()
    if not old:
        raise ReplacePlanError("请填写译文里现在使用的旧词。")
    if not new:
        raise ReplacePlanError("请填写这次要改用的新词。")
    if old == new:
        raise ReplacePlanError("旧词与新词相同，替换不会产生变化，请填写不同的新词。")
    return old, new


def parse_id_list(raw: Any, *, field: str = "编号列表") -> list[int]:
    """Parse a comma-separated id list (or an iterable of ids) into ints.

    Duplicates are removed while preserving first-seen order.
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        parts = [str(item) for item in raw]
    else:
        parts = str(raw).split(",")
    ids: list[int] = []
    seen: set[int] = set()
    for part in parts:
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except (TypeError, ValueError) as exc:
            raise ReplacePlanError(f"{field}含有无效编号：{part!r}") from exc
        if value not in seen:
            seen.add(value)
            ids.append(value)
    return ids


def parse_checkbox_ids(values: Sequence[str]) -> list[int]:
    """Parse repeated form fields such as ``source_ids=1&source_ids=2``."""
    ids: list[int] = []
    seen: set[int] = set()
    for raw in values:
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError) as exc:
            raise ReplacePlanError("勾选的句子编号无效，请刷新讲义页后重试。") from exc
        if value not in seen:
            seen.add(value)
            ids.append(value)
    return ids


def literal_replace(text: str, old_word: str, new_word: str) -> str:
    """Replace every literal occurrence of ``old_word`` in ``text``."""
    if not old_word:
        raise ReplacePlanError("旧词不能为空。")
    return text.replace(old_word, new_word)


def highlight_term(text: Any, word: str) -> Markup:
    """Escape ``text`` and wrap literal occurrences of ``word`` in ``<mark>``.

    The search is a plain substring match on the escaped strings, so no regular
    expression semantics (and no injection) are involved.
    """
    safe_text = str(escape("" if text is None else text))
    safe_word = str(escape(word or ""))
    if not safe_word:
        return Markup(safe_text)
    return Markup(
        safe_text.replace(
            safe_word, f'<mark class="term-hit">{safe_word}</mark>'
        )
    )


def _brief(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "position": row["position"],
        "text": row["text"],
    }


def _position_key(row: Mapping[str, Any]) -> tuple[int, int]:
    return (row["position"], row["id"])


# --------------------------------------------------------------------------
# preview planning
# --------------------------------------------------------------------------


def plan_replacement(
    *,
    checked_source_ids: Sequence[int],
    sources: Sequence[Mapping[str, Any]],
    targets: Sequence[Mapping[str, Any]],
    pair_edges: Sequence[tuple[int, int]],
    old_word: str,
    new_word: str,
) -> dict[str, Any]:
    """Build the deduplicated, annotated preview plan.

    Parameters
    ----------
    checked_source_ids:
        Source sentence ids ticked for this round, in submission order.
    sources/targets:
        Mappings (sqlite ``Row`` or dict) with ``id``, ``position``, ``text``.
    pair_edges:
        Direct correspondences as ``(source_id, target_id)`` pairs.
    """
    old_word = (old_word or "").strip()
    new_word = (new_word or "").strip()
    if not old_word:
        raise ReplacePlanError("请填写译文里现在使用的旧词。")
    if not new_word:
        raise ReplacePlanError("请填写这次要改用的新词。")

    checked_ids = list(dict.fromkeys(int(sid) for sid in checked_source_ids))
    checked_set = set(checked_ids)
    if not checked_ids:
        raise ReplacePlanError("请至少勾选一句本次要改译法的原文。")

    source_by_id = {row["id"]: row for row in sources}
    target_by_id = {row["id"]: row for row in targets}

    unknown_sources = [sid for sid in checked_ids if sid not in source_by_id]
    if unknown_sources:
        raise ReplacePlanError(
            "勾选的原文句不存在或已被删除，请刷新讲义页后重新勾选。"
        )

    pairs_by_target: dict[int, list[int]] = defaultdict(list)
    pairs_by_source: dict[int, list[int]] = defaultdict(list)
    for source_id, target_id in pair_edges:
        if source_id in source_by_id and target_id in target_by_id:
            pairs_by_target[target_id].append(source_id)
            pairs_by_source[source_id].append(target_id)

    def source_order(sid: int) -> tuple[int, int]:
        row = source_by_id[sid]
        return _position_key(row)

    candidates: list[dict[str, Any]] = []
    total_occurrences = 0

    # Targets are iterated in their book order so the preview is stable.
    for target in sorted(targets, key=_position_key):
        target_id = target["id"]
        paired_source_ids = sorted(
            set(pairs_by_target.get(target_id, [])), key=source_order
        )
        # Only targets directly corresponding to a ticked source qualify.
        if not any(sid in checked_set for sid in paired_source_ids):
            continue
        current_text = target["text"] or ""
        occurrences = current_text.count(old_word)
        if occurrences == 0:
            # Directly paired with a ticked source but the old term is absent.
            continue

        checked_paired = [sid for sid in paired_source_ids if sid in checked_set]
        unchecked_paired = [
            sid for sid in paired_source_ids if sid not in checked_set
        ]
        preview_text = literal_replace(current_text, old_word, new_word)
        total_occurrences += occurrences

        candidates.append(
            {
                "target_id": target_id,
                "target_position": target["position"],
                "current_text": current_text,
                "preview_text": preview_text,
                "occurrences": occurrences,
                "paired_source_ids": paired_source_ids,
                "checked_source_ids": checked_paired,
                "unchecked_source_ids": unchecked_paired,
                "paired_sources": [
                    _brief(source_by_id[sid]) for sid in paired_source_ids
                ],
                "unchecked_sources": [
                    _brief(source_by_id[sid]) for sid in unchecked_paired
                ],
                "selectable": not unchecked_paired,
            }
        )

    selectable = [c for c in candidates if c["selectable"]]
    blocked = [c for c in candidates if not c["selectable"]]
    return {
        "old_word": old_word,
        "new_word": new_word,
        "checked_source_ids": checked_ids,
        "candidates": candidates,
        "candidate_count": len(candidates),
        "selectable_count": len(selectable),
        "blocked_count": len(blocked),
        "total_occurrences": total_occurrences,
    }


# --------------------------------------------------------------------------
# save-time batch verification
# --------------------------------------------------------------------------


def evaluate_save(
    *,
    selected_target_ids: Sequence[int],
    snapshots: Mapping[int, Mapping[str, Any]],
    checked_source_ids: Sequence[int],
    sources_by_id: Mapping[int, Mapping[str, Any]],
    targets_by_id: Mapping[int, Mapping[str, Any]],
    pairs_by_target: Mapping[int, Sequence[int]],
    old_word: str,
    new_word: str,
) -> tuple[list[tuple[int, str]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Verify the chosen batch against its preview snapshots.

    Returns ``(updates, problems, review_items)``:

    * ``updates`` is a list of ``(target_id, preview_text)`` ready to write;
      it is empty-equivalent when ``problems`` is non-empty (the caller must
      reject the whole batch).
    * ``problems`` lists every failing selected sentence with a machine-readable
      ``problem`` code and a Chinese ``problem_label``.
    * ``review_items`` mirrors the submitted selection with live/current data
      for the "mark sentences to re-review" rendering.
    """
    old_word = (old_word or "").strip()
    new_word = (new_word or "").strip()
    checked_set = set(int(sid) for sid in checked_source_ids)

    selected_ids = list(dict.fromkeys(int(tid) for tid in selected_target_ids))
    updates: list[tuple[int, str]] = []
    problems: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []

    def source_briefs(ids: Sequence[int]) -> list[dict[str, Any]]:
        rows = [sources_by_id[sid] for sid in ids if sid in sources_by_id]
        return [_brief(row) for row in sorted(rows, key=_position_key)]

    for target_id in selected_ids:
        snapshot = snapshots.get(target_id) or {}
        target = targets_by_id.get(target_id)
        current_pair_ids = sorted(
            set(pairs_by_target.get(target_id, ())),
            key=lambda sid: (
                sources_by_id[sid]["position"] if sid in sources_by_id else 10**9,
                sid,
            ),
        )
        snapshot_pair_ids = [int(sid) for sid in snapshot.get("pair_ids", [])]

        item: dict[str, Any] = {
            "target_id": target_id,
            "target_position": target["position"] if target is not None else None,
            "current_text": target["text"] if target is not None else None,
            "base_text": snapshot.get("base_text"),
            "preview_text": snapshot.get("preview_text"),
            "snapshot_pair_ids": sorted(set(snapshot_pair_ids)),
            "current_pair_ids": current_pair_ids,
            "snapshot_sources": source_briefs(snapshot_pair_ids),
            "current_sources": source_briefs(current_pair_ids),
            "problem": None,
            "problem_label": None,
            "pair_added": [],
            "pair_removed": [],
        }

        problem = None
        label = None

        if not snapshot:
            problem = "snapshot_missing"
            label = "缺少这条译句的预览快照，请重新生成预览。"
        elif target is None:
            problem = "deleted"
            label = f"选中的译文（编号 {target_id}）已被删除，无法保存。"
        else:
            base_text = snapshot.get("base_text")
            preview_text = snapshot.get("preview_text")
            expected_preview = literal_replace(base_text or "", old_word, new_word)
            if preview_text != expected_preview:
                problem = "snapshot_invalid"
                label = "预览文字与旧词/新词的字面替换结果不一致，请重新生成预览。"
            elif target["text"] != base_text:
                problem = "text_changed"
                label = "预览之后这条译句的文字被改过，与预览不一致。"
            elif set(current_pair_ids) != set(snapshot_pair_ids):
                added = sorted(set(current_pair_ids) - set(snapshot_pair_ids))
                removed = sorted(set(snapshot_pair_ids) - set(current_pair_ids))
                item["pair_added"] = added
                item["pair_removed"] = removed
                details = []
                if added:
                    details.append("新增对照原文 " + "、".join(f"#{i}" for i in added))
                if removed:
                    details.append("移除对照原文 " + "、".join(f"#{i}" for i in removed))
                problem = "pairs_changed"
                label = "这条译句的直接对照与预览不一致（" + "；".join(details) + "）。"
            elif not set(snapshot_pair_ids) <= checked_set:
                problem = "not_eligible"
                label = "这条译句还对照本次未勾选的原文，不能随本批保存。"

        if problem is not None:
            item["problem"] = problem
            item["problem_label"] = label
            problems.append(item)
        else:
            updates.append((target_id, str(snapshot["preview_text"])))
        review_items.append(item)

    return updates, problems, review_items
