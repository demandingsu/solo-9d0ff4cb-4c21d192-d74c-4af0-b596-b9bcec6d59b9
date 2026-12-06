"""Tests for the sentence-scoped term-replacement workflow."""

import html
import re
import sqlite3

import pytest
from werkzeug.datastructures import MultiDict

import app as app_module
import seed_demo
import term_replace


def form_data(pairs):
    """Build form data that preserves repeated keys (e.g. several checkboxes)."""
    return MultiDict(pairs)


# --------------------------------------------------------------------------
# fixtures and helpers
# --------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    application = app_module.create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "replace.db")}
    )
    with application.test_client() as test_client:
        test_client.get("/")
        yield test_client, application


def db_of(application):
    return sqlite3.connect(application.config["DATABASE"])


def add_sentence(client, kind, text):
    response = client.post(
        "/doc/1/sentence", data={"kind": kind, "text": text}
    )
    assert response.status_code == 302, response.get_data(as_text=True)


def ids(application, table):
    with db_of(application) as db:
        return [
            row[0]
            for row in db.execute(
                f"SELECT id FROM {table} ORDER BY position, id"
            )
        ]


def add_pair_direct(application, source_id, target_id):
    with db_of(application) as db:
        db.execute(
            "INSERT OR IGNORE INTO pair (source_id, target_id) VALUES (?, ?)",
            (source_id, target_id),
        )
        db.commit()


def preview_html(client, source_ids, old="道路", new="道"):
    data = [("old_word", old), ("new_word", new)]
    data.extend(("source_ids", str(sid)) for sid in source_ids)
    response = client.post("/doc/1/replace/preview", data=form_data(data))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_data(as_text=True)


def parse_snapshots(page):
    """Extract every snap_<id>_<field> hidden value from a preview page."""
    snaps = {}
    for match in re.finditer(
        r'name="snap_(\d+)_(base|preview|pairs)"\s+value="([^"]*)"', page
    ):
        target_id, field, value = match.groups()
        snaps.setdefault(int(target_id), {})[field] = html.unescape(value)
    checked = re.search(r'name="checked_source_ids" value="([^"]*)"', page)
    checked_ids = [int(x) for x in checked.group(1).split(",") if x] if checked else []
    checkboxes = [
        int(m.group(1))
        for m in re.finditer(
            r'name="target_ids" value="(\d+)"[^>]*class="pv-target-check"', page
        )
    ]
    # The class/attribute order in the template is value then class; also
    # accept the reverse ordering used by a plain regex over the input tag.
    if not checkboxes:
        checkboxes = [
            int(m.group(1))
            for m in re.finditer(
                r'<input type="checkbox" name="target_ids" value="(\d+)" '
                r'class="pv-target-check" checked>',
                page,
            )
        ]
    return snaps, checked_ids, checkboxes


def save_from_preview(client, page, selected=None, words=("道路", "道")):
    snaps, checked_ids, default_checked = parse_snapshots(page)
    if selected is None:
        selected = default_checked
    data = [
        ("old_word", words[0]),
        ("new_word", words[1]),
        ("checked_source_ids", ",".join(str(i) for i in checked_ids)),
    ]
    for target_id in selected:
        data.append(("target_ids", str(target_id)))
        snap = snaps[target_id]
        data.append((f"snap_{target_id}_base", snap["base"]))
        data.append((f"snap_{target_id}_preview", snap["preview"]))
        data.append((f"snap_{target_id}_pairs", snap["pairs"]))
    return client.post("/doc/1/replace/save", data=form_data(data))


def target_texts(application):
    with db_of(application) as db:
        return [
            (row[0], row[1], row[2])
            for row in db.execute(
                "SELECT id, position, text FROM target_sentence ORDER BY position"
            )
        ]


def pair_set(application):
    with db_of(application) as db:
        return set(
            db.execute("SELECT source_id, target_id FROM pair").fetchall()
        )


# --------------------------------------------------------------------------
# pure planning / verification
# --------------------------------------------------------------------------


def test_plan_dedups_shared_target_and_applies_all_literal_occurrences():
    sources = [
        {"id": 1, "position": 1, "text": "S1"},
        {"id": 2, "position": 2, "text": "S2"},
        {"id": 3, "position": 3, "text": "S3"},
        {"id": 4, "position": 4, "text": "S4"},
    ]
    targets = [
        {"id": 10, "position": 1, "text": "道路A道路"},  # paired S1,S2
        {"id": 11, "position": 2, "text": "道路B"},      # paired S2,S3 shared
        {"id": 12, "position": 3, "text": "道路C"},      # paired S4 only
        {"id": 13, "position": 4, "text": "没有旧词"},    # paired S1 only
    ]
    edges = [(1, 10), (2, 10), (2, 11), (3, 11), (4, 12), (1, 13)]

    plan = term_replace.plan_replacement(
        checked_source_ids=[1, 2],
        sources=sources,
        targets=targets,
        pair_edges=edges,
        old_word="道路",
        new_word="道",
    )

    assert [c["target_id"] for c in plan["candidates"]] == [10, 11]
    first, second = plan["candidates"]
    assert first["occurrences"] == 2
    assert first["preview_text"] == "道A道"
    assert first["selectable"] is True
    assert first["unchecked_source_ids"] == []
    assert first["paired_source_ids"] == [1, 2]

    assert second["selectable"] is False
    assert [s["id"] for s in second["unchecked_sources"]] == [3]
    assert second["unchecked_sources"][0]["text"] == "S3"
    assert second["preview_text"] == "道B"
    assert plan["blocked_count"] == 1
    assert plan["selectable_count"] == 1
    assert plan["total_occurrences"] == 3


def test_plan_requires_checked_sources_and_known_ids():
    with pytest.raises(term_replace.ReplacePlanError):
        term_replace.plan_replacement(
            checked_source_ids=[], sources=[], targets=[], pair_edges=[],
            old_word="a", new_word="b",
        )
    with pytest.raises(term_replace.ReplacePlanError):
        term_replace.plan_replacement(
            checked_source_ids=[99],
            sources=[{"id": 1, "position": 1, "text": "s"}],
            targets=[], pair_edges=[], old_word="a", new_word="b",
        )


def test_normalize_words_rejects_empty_and_equal():
    with pytest.raises(term_replace.ReplacePlanError):
        term_replace.normalize_words("", "x")
    with pytest.raises(term_replace.ReplacePlanError):
        term_replace.normalize_words("x", "  ")
    with pytest.raises(term_replace.ReplacePlanError):
        term_replace.normalize_words("x", "x")
    assert term_replace.normalize_words("  道路 ", " 道 ") == ("道路", "道")


def test_highlight_escapes_and_marks_literal_matches():
    markup = str(term_replace.highlight_term("a<b> c", "<"))
    assert "<b>" not in markup
    assert "b&gt;" in markup
    assert '<mark class="term-hit">&lt;</mark>' in markup
    assert markup.count('mark class="term-hit"') == 1
    assert term_replace.highlight_term("x", "") == "x"


# --------------------------------------------------------------------------
# HTML preview
# --------------------------------------------------------------------------


def _build_shared_scenario(client, application):
    for text in ("S1", "S2", "S3", "S4"):
        add_sentence(client, "source", text)
    for text in ("T1 道路x2 道路", "T2 道路 shared", "T3 道路 solo", "T4 plain"):
        add_sentence(client, "target", text)
    src = ids(application, "source_sentence")
    tgt = ids(application, "target_sentence")
    # T1 shares S1/S2 (both checked in the test); T2 shares S2/S3 (S3 unchecked).
    for s, t in [(src[0], tgt[0]), (src[1], tgt[0]),
                 (src[1], tgt[1]), (src[2], tgt[1]),
                 (src[3], tgt[2]), (src[0], tgt[3])]:
        add_pair_direct(application, s, t)
    return src, tgt


def test_html_preview_lists_once_and_marks_blocked_shared_target(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)

    page = preview_html(test_client, [src[0], src[1]])

    # Both candidate translation sentences appear, each exactly once.
    assert page.count(f'id="pv-target-{tgt[0]}"') == 1
    assert page.count(f'id="pv-target-{tgt[1]}"') == 1
    assert f'id="pv-target-{tgt[2]}"' not in page  # only paired with unchecked S4
    # Raw texts also appear inside the snapshot hidden inputs of T1.
    assert "T1 道x2 道" in page
    # T2 is blocked (no snapshot hidden field); its visible text is highlighted.
    assert 'T2 <mark class="term-hit">道路</mark> shared' in page
    assert 'T2 <mark class="term-hit">道</mark> shared' in page
    # Highlighted old/new terms are present.
    assert 'mark class="term-hit">道路</mark>' in page
    assert 'mark class="term-hit">道</mark>' in page
    # The blocked shared target names the unchecked source and is not a checkbox.
    blocked_block = page.split(f'id="pv-target-{tgt[1]}"', 1)[1].split('class="pv-item', 1)[0]
    assert "不可勾选" in blocked_block
    assert "S3" in blocked_block
    assert f'name="target_ids" value="{tgt[1]}"' not in blocked_block
    # Only the selectable target carries a save checkbox + snapshot.
    assert f'name="target_ids" value="{tgt[0]}"' in page
    assert f'name="snap_{tgt[0]}_base"' in page
    assert f'name="snap_{tgt[1]}_base"' not in page
    # Summary counters.
    assert "直接对照勾选原文且含旧词的译句" in page


def test_html_preview_validation_errors(client):
    test_client, _ = client
    add_sentence(test_client, "source", "S1")
    add_sentence(test_client, "target", "道路句子")

    response = test_client.post(
        "/doc/1/replace/preview", data={"old_word": "道路", "new_word": "道"}
    )
    assert response.status_code == 400
    assert "请至少勾选" in response.get_data(as_text=True)

    response = test_client.post(
        "/doc/1/replace/preview",
        data=form_data([("source_ids", "1"), ("old_word", ""), ("new_word", "道")]),
    )
    assert response.status_code == 400
    assert "旧词" in response.get_data(as_text=True)

    response = test_client.post(
        "/doc/1/replace/preview",
        data=form_data([("source_ids", "1"), ("old_word", "x"), ("new_word", "x")]),
    )
    assert response.status_code == 400
    assert "相同" in response.get_data(as_text=True)

    response = test_client.post(
        "/doc/1/replace/preview",
        data=form_data([("source_ids", "999"), ("old_word", "道路"), ("new_word", "道")]),
    )
    assert response.status_code == 400
    assert "不存在或已被删除" in response.get_data(as_text=True)


# --------------------------------------------------------------------------
# HTML save happy paths
# --------------------------------------------------------------------------


def test_html_save_updates_only_selected_and_preserves_order_pairs_breaks(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    layout_before = test_client.get("/doc/1/layout.json").get_json()

    page = preview_html(test_client, [src[0], src[1], src[2]])
    snaps, checked_ids, checkboxes = parse_snapshots(page)
    # With S3 now checked too, the previously blocked T2 is selectable.
    assert set(checkboxes) == {tgt[0], tgt[1]}
    assert set(checked_ids) == {src[0], src[1], src[2]}

    response = save_from_preview(test_client, page)
    assert response.status_code == 302
    assert "/doc/1?message=" in response.headers["Location"]
    assert response.headers["Location"].endswith("#replace-panel")

    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[tgt[0]] == "T1 道x2 道"          # all 2 occurrences replaced
    assert texts[tgt[1]] == "T2 道 shared"         # shared target saved once
    assert texts[tgt[2]] == "T3 道路 solo"         # not in this preview batch
    assert texts[tgt[3]] == "T4 plain"
    # Positions are still 1..N in original order.
    positions = [pos for _id, pos, _t in target_texts(application)]
    assert positions == [1, 2, 3, 4]
    # Correspondences untouched.
    assert pair_set(application) == {
        (src[0], tgt[0]), (src[1], tgt[0]),
        (src[1], tgt[1]), (src[2], tgt[1]),
        (src[3], tgt[2]), (src[0], tgt[3]),
    }
    # No page breaks existed in this scenario; the layout indices are unchanged.
    with db_of(application) as db:
        assert db.execute("SELECT COUNT(*) FROM page_break").fetchone()[0] == 0
    layout_after = test_client.get("/doc/1/layout.json").get_json()
    assert layout_after["pages"] == layout_before["pages"]


def test_html_save_can_pick_subset_of_candidates(client):
    test_client, application = client
    _build_shared_scenario(test_client, application)
    page = preview_html(test_client, [1, 2, 3])  # ids are 1..4 sources
    _snaps, _checked, checkboxes = parse_snapshots(page)
    assert len(checkboxes) == 2

    # Save only the first candidate (target id 1 = T1).
    response = save_from_preview(test_client, page, selected=[checkboxes[0]])
    assert response.status_code == 302, response.get_data(as_text=True)
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[1] == "T1 道x2 道"
    assert texts[2] == "T2 道路 shared"  # candidate but deliberately not chosen


def test_save_without_any_target_rejected(client):
    test_client, application = client
    _build_shared_scenario(test_client, application)
    page = preview_html(test_client, [1, 2])
    response = save_from_preview(test_client, page, selected=[])
    assert response.status_code == 400
    assert "至少勾选一条" in response.get_data(as_text=True)
    # Nothing changed.
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[1].startswith("T1 道路")


# --------------------------------------------------------------------------
# save-time drift: mark and roll back the whole batch
# --------------------------------------------------------------------------


def test_save_rejects_when_selected_target_deleted_and_rolls_back_batch(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    page = preview_html(test_client, [src[0], src[1], src[2]])
    _snaps, _checked, checkboxes = parse_snapshots(page)
    assert len(checkboxes) == 2

    # Delete the first selected translation through the existing UI route.
    deleted_tid = checkboxes[0]
    response = test_client.post(
        "/doc/1/sentence/delete",
        data={"kind": "target", "sentence_id": str(deleted_tid)},
    )
    assert response.status_code == 302

    response = save_from_preview(test_client, page)
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert "整批保存已退回" in body
    assert "需重看" in body
    assert f'id="review-target-{deleted_tid}"' in body
    assert "已被删除" in body
    # The other selected sentence must NOT have been updated (atomic batch).
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    surviving = [tid for tid in checkboxes if tid != deleted_tid][0]
    assert texts[surviving] == "T2 道路 shared"


def test_save_rejects_text_drift_after_preview(client):
    test_client, application = client
    _build_shared_scenario(test_client, application)
    page = preview_html(test_client, [1, 2, 3])
    _snaps, _checked, checkboxes = parse_snapshots(page)
    drifted = checkboxes[0]
    with db_of(application) as db:
        db.execute(
            "UPDATE target_sentence SET text = ? WHERE id = ?",
            ("老师预览后手改的文字 道路", drifted),
        )
        db.commit()

    response = save_from_preview(test_client, page)
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert "文字被改过" in body
    assert f'id="review-target-{drifted}"' in body
    # Batch rolled back: the other candidate still has its old text.
    other = [tid for tid in checkboxes if tid != drifted][0]
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[other] == "T2 道路 shared"
    assert texts[drifted] == "老师预览后手改的文字 道路"


def test_save_rejects_pair_drift_after_preview(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    page = preview_html(test_client, [src[0], src[1], src[2]])
    _snaps, _checked, checkboxes = parse_snapshots(page)
    drifted = checkboxes[0]
    # Add a brand-new direct correspondence for the selected target.
    add_pair_direct(application, src[3], drifted)

    response = save_from_preview(test_client, page)
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert "直接对照与预览不一致" in body
    assert "新增对照原文" in body
    # No text was written anywhere in the batch.
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[drifted].startswith("T1 道路")
    other = [tid for tid in checkboxes if tid != drifted][0]
    assert texts[other] == "T2 道路 shared"


def test_edits_elsewhere_do_not_block_save(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    # Preview only the exclusive T1 via checking S1 alone (T1 pairs S1,S2 in
    # our fixture, so instead use the S1<->T4 plain target? No old term there.)
    # Build a clean exclusive candidate: check S4 whose T3 is exclusive.
    page = preview_html(test_client, [src[3]])
    _snaps, checked, checkboxes = parse_snapshots(page)
    assert checkboxes == [tgt[2]]  # T3

    # Unrelated revisions after preview: edit an unrelated translation text
    # and add an unrelated pair (S1 <-> T3 already? no; add S4<->T1).
    with db_of(application) as db:
        db.execute(
            "UPDATE target_sentence SET text = ? WHERE id = ?",
            ("T4 老师在别处改稿", tgt[3]),
        )
        db.execute(
            "INSERT OR IGNORE INTO pair (source_id, target_id) VALUES (?, ?)",
            (src[3], tgt[0]),
        )
        db.commit()

    response = save_from_preview(test_client, page)
    assert response.status_code == 302, response.get_data(as_text=True)
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[tgt[2]] == "T3 道 solo"
    assert texts[tgt[3]] == "T4 老师在别处改稿"


def test_forged_blocked_target_is_refused_at_save(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    # Checking only S2 leaves BOTH shared targets blocked: T1 also pairs the
    # unchecked S1 and T2 also pairs the unchecked S3, so no checkbox renders.
    page = preview_html(test_client, [src[1]])
    _snaps, _checked, checkboxes = parse_snapshots(page)
    assert checkboxes == []
    assert 'name="target_ids"' not in page

    blocked = tgt[1]
    data = [
        ("old_word", "道路"),
        ("new_word", "道"),
        ("checked_source_ids", str(src[1])),
        ("target_ids", str(blocked)),
        (f"snap_{blocked}_base", "T2 道路 shared"),
        (f"snap_{blocked}_preview", "T2 道 shared"),
        (f"snap_{blocked}_pairs", f"{src[1]},{src[2]}"),
    ]
    response = test_client.post("/doc/1/replace/save", data=form_data(data))
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert "未勾选的原文" in body
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[blocked] == "T2 道路 shared"


# --------------------------------------------------------------------------
# JSON API
# --------------------------------------------------------------------------


def test_json_preview_and_save_roundtrip(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)

    response = test_client.post(
        "/doc/1/replace/preview.json",
        json={"source_ids": [src[0], src[1]], "old_word": "道路", "new_word": "道"},
    )
    assert response.status_code == 200
    plan = response.get_json()
    assert [c["target_id"] for c in plan["candidates"]] == [tgt[0], tgt[1]]
    blocked = next(c for c in plan["candidates"] if c["target_id"] == tgt[1])
    assert blocked["selectable"] is False
    assert [s["id"] for s in blocked["unchecked_sources"]] == [src[2]]

    eligible = [c for c in plan["candidates"] if c["selectable"]]
    save_payload = {
        "old_word": "道路",
        "new_word": "道",
        "checked_source_ids": plan["checked_source_ids"],
        "selections": [
            {
                "target_id": c["target_id"],
                "base_text": c["current_text"],
                "preview_text": c["preview_text"],
                "pair_ids": c["paired_source_ids"],
            }
            for c in eligible
        ],
    }
    response = test_client.post("/doc/1/replace/save.json", json=save_payload)
    assert response.status_code == 200, response.get_data(as_text=True)
    result = response.get_json()
    assert result["ok"] is True
    assert result["count"] == 1
    assert result["replacements"] == 2
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[tgt[0]] == "T1 道x2 道"
    assert texts[tgt[1]] == "T2 道路 shared"


def test_json_save_drift_returns_problems_and_writes_nothing(client):
    test_client, application = client
    src, tgt = _build_shared_scenario(test_client, application)
    plan = test_client.post(
        "/doc/1/replace/preview.json",
        json={"source_ids": [src[0]], "old_word": "道路", "new_word": "道"},
    ).get_json()
    candidate = plan["candidates"][0]
    with db_of(application) as db:
        db.execute("UPDATE target_sentence SET text='changed after preview' WHERE id=?",
                   (candidate["target_id"],))
        db.commit()

    response = test_client.post(
        "/doc/1/replace/save.json",
        json={
            "old_word": "道路",
            "new_word": "道",
            "checked_source_ids": plan["checked_source_ids"],
            "selections": [
                {
                    "target_id": candidate["target_id"],
                    "base_text": candidate["current_text"],
                    "preview_text": candidate["preview_text"],
                    "pair_ids": candidate["paired_source_ids"],
                }
            ],
        },
    )
    assert response.status_code == 400
    payload = response.get_json()
    assert payload["error"] == "batch_verification_failed"
    assert payload["problems"][0]["problem"] == "text_changed"
    texts = dict((tid, text) for tid, _pos, text in target_texts(application))
    assert texts[candidate["target_id"]] == "changed after preview"


def test_json_preview_validation_error(client):
    test_client, _ = client
    response = test_client.post(
        "/doc/1/replace/preview.json", json={"source_ids": [], "old_word": "a", "new_word": "b"}
    )
    assert response.status_code == 400
    assert "至少勾选" in response.get_json()["error"]


# --------------------------------------------------------------------------
# demo seed script + full narrative on the seeded graph
# --------------------------------------------------------------------------


def test_seed_demo_is_idempotent_and_matches_narrative(tmp_path):
    db_path = tmp_path / "demo.db"
    first = seed_demo.seed_demo(str(db_path))
    assert first["skipped"] is False
    assert len(first["source_ids"]) == 6
    assert len(first["target_ids"]) == 5

    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("SELECT COUNT(*) AS c FROM pair").fetchone()["c"] == 6
        brk = db.execute("SELECT k, t FROM page_break").fetchall()
        assert [tuple(r) for r in brk] == [(3, 2)]
        shared = db.execute(
            """SELECT t.id FROM target_sentence t
               JOIN pair p ON p.target_id = t.id
               GROUP BY t.id HAVING COUNT(DISTINCT p.source_id) = 2"""
        ).fetchall()
        assert [r[0] for r in shared] == [first["target_ids"][1]]

    second = seed_demo.seed_demo(str(db_path))
    assert second["skipped"] is True
    reset = seed_demo.seed_demo(str(db_path), reset=True)
    assert reset["skipped"] is False


def test_full_demo_narrative_through_http(tmp_path):
    db_path = tmp_path / "demo-http.db"
    seed_demo.seed_demo(str(db_path))
    application = app_module.create_app(
        {"TESTING": True, "DATABASE": str(db_path)}
    )
    with application.test_client() as test_client:
        # Step 1: tick only source 1 and 2 -> T1 eligible, shared T2 blocked.
        response = test_client.post(
            "/doc/1/replace/preview",
            data=form_data([("old_word", "道路"), ("new_word", "道"),
                            ("source_ids", "1"), ("source_ids", "2")]),
        )
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        # Target positions in seed: T1 id=1, T2 id=2.
        assert 'id="pv-target-1"' in body
        assert 'id="pv-target-2"' in body
        assert 'id="pv-target-3"' not in body
        block2 = body.split('id="pv-target-2"', 1)[1].split('class="pv-item', 1)[0]
        assert "不可勾选" in block2
        assert "第 3 句" in block2
        assert "When the great Way" in block2
        assert 'name="target_ids" value="2"' not in block2

        # Step 2: tick sources 1,2,3 -> T2 becomes selectable with 3 hits.
        response = test_client.post(
            "/doc/1/replace/preview",
            data=form_data([("old_word", "道路"), ("new_word", "道"),
                            ("source_ids", "1"), ("source_ids", "2"), ("source_ids", "3")]),
        )
        body = response.get_data(as_text=True)
        assert 'name="target_ids" value="1"' in body
        assert 'name="target_ids" value="2"' in body
        assert "含旧词 3 处" in body

        # Save both eligible sentences using snapshots parsed from the page.
        snaps, checked_ids, checkboxes = parse_snapshots(body)
        assert set(checkboxes) == {1, 2}
        save_data = [
            ("old_word", "道路"), ("new_word", "道"),
            ("checked_source_ids", ",".join(map(str, checked_ids))),
        ]
        for tid in checkboxes:
            save_data.append(("target_ids", str(tid)))
            save_data.append((f"snap_{tid}_base", snaps[tid]["base"]))
            save_data.append((f"snap_{tid}_preview", snaps[tid]["preview"]))
            save_data.append((f"snap_{tid}_pairs", snaps[tid]["pairs"]))
        saved = test_client.post("/doc/1/replace/save", data=form_data(save_data), follow_redirects=True)
        assert saved.status_code == 200, saved.get_data(as_text=True)
        assert "已保存 2 条译句" in saved.get_data(as_text=True)

        with sqlite3.connect(db_path) as db:
            rows = dict(
                db.execute("SELECT id, text FROM target_sentence").fetchall()
            )
            pair_count = db.execute("SELECT COUNT(*) AS c FROM pair").fetchone()[0]
            breaks = [tuple(r) for r in db.execute("SELECT k, t FROM page_break")]
            positions = [
                r[0]
                for r in db.execute(
                    "SELECT position FROM target_sentence ORDER BY position"
                )
            ]
        assert rows[1] == "可以言说的道，不是永恒的道。"
        assert rows[2] == "可以行走的道，不是恒常的道；伟大的道被抛弃时，仁义便出现了。"
        # Unticked sources 4/5 keep their targets untouched.
        assert "道路生出一" in rows[3]
        assert "天取法于道路，道路取法于自然" in rows[4]
        assert "道路" not in rows[5]
        assert pair_count == 6
        assert breaks == [(3, 2)]
        assert positions == [1, 2, 3, 4, 5]

        # The handout page still renders and the layout is intact.
        page_response = test_client.get("/doc/1")
        assert page_response.status_code == 200
        layout = test_client.get("/doc/1/layout.json").get_json()
        assert len(layout["pages"]) == 2  # fixed break at (3,2) splits pages


def test_demo_post_preview_edit_marks_and_rolls_back(tmp_path):
    db_path = tmp_path / "demo-drift.db"
    seed_demo.seed_demo(str(db_path))
    application = app_module.create_app(
        {"TESTING": True, "DATABASE": str(db_path)}
    )
    with application.test_client() as test_client:
        plan = test_client.post(
            "/doc/1/replace/preview.json",
            json={"source_ids": [1, 4, 5], "old_word": "道路", "new_word": "道"},
        ).get_json()
        # T1 (S1) is not in checked set here? checked 1,4,5 -> candidates T1?
        # T1 pairs only S1 in seed graph (yes (1,1)), so T1 IS included.
        ids = [c["target_id"] for c in plan["candidates"]]
        assert ids == [1, 3, 4]  # T1 (2 hits), T3 (1), T4 (2)

        # Simulate a post-preview revision of T3 (teacher edits the draft).
        with sqlite3.connect(db_path) as db:
            db.execute("UPDATE target_sentence SET text=? WHERE id=3",
                       ("道路生出一（老师已改稿）",))
            db.commit()

        payload = {
            "old_word": "道路", "new_word": "道",
            "checked_source_ids": plan["checked_source_ids"],
            "selections": [
                {
                    "target_id": c["target_id"],
                    "base_text": c["current_text"],
                    "preview_text": c["preview_text"],
                    "pair_ids": c["paired_source_ids"],
                }
                for c in plan["candidates"]
            ],
        }
        response = test_client.post("/doc/1/replace/save.json", json=payload)
        assert response.status_code == 400
        problems = response.get_json()["problems"]
        drifted = [p for p in problems if p["target_id"] == 3]
        assert len(drifted) == 1 and drifted[0]["problem"] == "text_changed"
        assert {p["target_id"] for p in problems} == {3}

        # Whole batch rolled back: T1 and T4 still contain the old term.
        with sqlite3.connect(db_path) as db:
            texts = dict(db.execute("SELECT id, text FROM target_sentence").fetchall())
        assert "道路" in texts[1]
        assert "道路" in texts[4]
        assert texts[3] == "道路生出一（老师已改稿）"
