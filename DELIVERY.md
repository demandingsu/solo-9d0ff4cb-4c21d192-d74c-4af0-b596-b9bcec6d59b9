# 按句换译词功能 · 交付报告

日期：2026-12-06　分支：main（工作区改动，未提交）

## 1. 需求与实现对照

需求（用户原话要点）与本次实现逐条对应：

| 需求 | 实现 |
| --- | --- |
| 同一译词不必处处改；老师在讲义页勾选本次要改的**原文句**，填旧词、新词 | 讲义页 `/doc/<id>` 新增「按句更换译词」卡片：6 句（演示数据）原文复选清单，每项显示句序、原文与当前直接对照的译文编号；旧词/新词输入；`POST /doc/<id>/replace/preview` |
| 找出**直接对照**且含旧词的译句，**每句只列一次** | `term_replace.plan_replacement()` 只从 `pair` 表的直接对照出发（不按排版同行推断），按译文句序遍历、按 target id 去重；一个译文对照多句勾选原文也只产生一条候选 |
| 预览**按字面换掉全部旧词** | `str.replace(old, new)` 全量字面替换（非正则），返回 `preview_text` 与 `occurrences=text.count(old)`；页面用 `term_highlight` 过滤器先转义再高亮旧词/新词 |
| 译句若还对照**未勾选原文**，列出这些原文，该译句**不可勾选** | 候选计算 `unchecked_sources`（含编号+文本，按句序）；模板渲染琥珀色阻断卡与未勾选原文清单，不输出复选框与快照；保存端 `evaluate_save()` 再校验 `快照对照集合 ⊆ 本次勾选集合`，伪造请求返回 400 `not_eligible` |
| 老师从预览里挑要保存的译句 | 每条可选译句一个 `target_ids` 复选框（默认全选，可取消），附全选/清空按钮（无 JS 也可用）；支持只保存子集（有测试） |
| 保存时**只核对这批译句的文字及各自直接对照**，别处改稿无需重做预览 | 预览为每条候选携带无状态快照（基线文字、预览文字、对照 source id 集合、本批勾选集合）；保存时仅对所选 target 复核：存在性、`当前文字 == 快照基线`、`当前 pair 集合 == 快照 pair 集合`、快照与所提交新旧词自洽、对照均在勾选集内。无关句子/对照/分页的改动不参与判定（有实测） |
| 选中译句被删，或文字、对照与预览对不上 → 标出要重看的译句并**退回整批** | `evaluate_save()` 收集全部问题项（`deleted`/`text_changed`/`pairs_changed`/`snapshot_invalid`/`snapshot_missing`/`not_eligible`）；HTML 路由返回 400 并在 `#replace-review` 用红色卡片逐条标注「需重看」、原因、预览时/当前文字与对照差异；**先全部校验、后在一个事务里 UPDATE，任一失败则零写入**（有测试与实测） |
| 换词只更新勾选译句文字，保留句序、对照、分页 | 写入语句仅 `UPDATE target_sentence SET text=? WHERE id=? AND document_id=?`；不触碰 position/pair/page_break；测试断言位置 1..N、pair 集合不变、`(3,2)` 分页点保留、`layout.json` 页/行索引结构不变 |
| 用现有 Docker Compose 启动，从讲义页演示 | `docker-compose.yml` 未改；`Dockerfile` 仅把新增 `term_replace.py`、`seed_demo.py` 加入 COPY，并把启动命令改为「幂等播种演示数据 → 原 gunicorn 命令」；讲义页顶部有 `#replace-panel` 锚点入口。README 有完整演示步骤 |

## 2. 改动文件

新增：

- `term_replace.py`（约 364 行）：纯逻辑层——词表归一化、id 解析、字面替换、HTML 转义高亮、预览规划 `plan_replacement()`、批次核对 `evaluate_save()`；不依赖 Flask 上下文，可直接单测。
- `seed_demo.py`（约 199 行）：《道德经》双语演示讲义播种脚本，幂等，支持 `--db`/`--reset`；数据专门构造共用译句、多处旧词、无旧词译文与合法固定分页点。
- `tests/test_replace.py`（20 个用例）：纯逻辑 + Flask 测试客户端的 HTML/JSON 双流程 + 种子脚本 + 完整演示叙事与漂移回滚。
- `conftest.py`：把仓库根加入 `sys.path`，保证 `pytest` 控制台入口与 `python -m pytest` 都能导入 `app`/`layout`。
- `DELIVERY.md`：本报告。

修改：

- `app.py`：导入 `term_replace` 并注册 `term_highlight` Jinja 过滤器；`_render_state()` 支持额外模板上下文；新增 `_replace_parts()`/`_replace_form_state()`/`_preview_plan()`/`_load_save_snapshot()`/`_apply_batch()`；新增 4 条路由：
  - `POST /doc/<id>/replace/preview`（HTML 预览）
  - `POST /doc/<id>/replace/save`（HTML 批次保存）
  - `POST /doc/<id>/replace/preview.json`
  - `POST /doc/<id>/replace/save.json`
  既有路由与数据模型未改。
- `templates/handout.html`：新增换词卡片的样式、查询表单（原文复选清单+新旧词）、预览候选卡（高亮、替换数、对照原文、阻断说明、快照 hidden）、保存退回的「需重看」复核区、全选/清空小段 JS（渐进增强）、页眉锚点入口。
- `Dockerfile`：COPY 新模块与种子脚本；CMD 改为 `sh -c "python seed_demo.py && exec gunicorn --bind 0.0.0.0:8000 --workers 2 app:app"`（gunicorn 参数与原来一致）。
- `README.md`：新增「按句更换译词」章节、路由/快照语义、演示数据与命令、测试说明。
- `tests/` 原有两个测试文件未改动。

数据模型、`layout.py` 排版引擎、`docker-compose.yml`、`requirements.txt` 均未改动；新功能不新增数据表（预览快照随表单携带，符合“只核对这批”的无状态批次语义）。

## 3. 关键设计说明

- **“直接对照”严格等于 `pair` 表关系**。排版行可能因一对多/交叉合并多句，但那是布局结果，不是对照关系；候选发现与阻断判定都只走 `pair`。
- **去重发生在候选遍历层**：以 target 为单位、按 target `(position, id)` 排序输出，天然保证“每句只列一次”和预览顺序稳定。
- **阻断是规则也是服务端校验**：被阻断的句子在 UI 上没有复选框/快照；保存端仍用 `checked_source_ids` 与快照对照集合复核，防止绕过页面直接 POST。
- **乐观批次 + 预览快照**：预览响应的保存表单携带每条可选译句的 `snap_<id>_base`（预览时原文）、`snap_<id>_preview`（预览结果）、`snap_<id>_pairs`（对照 source id，按句序）。保存时以数据库当前状态与快照比对；快照不依赖服务端会话/密钥，重建页面即可重新预览。
- **整批原子性**：`evaluate_save()` 是纯只读核对；只要有一条问题就不执行任何 UPDATE；全部通过后才在同一连接事务内逐条更新并 `commit()`，写库异常 `rollback()` 并报错。
- **只改文字**：UPDATE 列表只有 `text`；句序由既有 position 机制保持，对照与分页表不被触碰，因此排版结果不变。
- **转义与高亮**：先 `markupsafe.escape` 整段文本与词，再做字面子串替换注入 `<mark>`，中文词与含 `&<>` 的词都安全；表单值经 Jinja 自动转义。

## 4. 实测结果

### 4.1 自动化测试（本沙箱 Python 3.11 + 临时虚拟环境，Flask 3.1.3 / pytest 9.2，版本与 requirements 一致）

```
$ python -m pytest -q tests
................................................................... [100%]
63 passed in 3.04s
$ pytest -q tests          # 控制台入口（加 conftest.py 后）
................................................................... [100%]
63 passed in 3.03s
```

- 改动前基线：`43 passed`（`tests/test_app.py` 7 + `tests/test_layout.py` 36）。
- 新增 `tests/test_replace.py`：`20 passed`，覆盖：
  1. 规划去重 + 共用译文 + 全量字面替换 + 出现次数；
  2. 空勾选/未知 id/空词/同词校验；
  3. 高亮转义；
  4. HTML 预览：候选去重、阻断卡列出未勾选原文、阻断句无复选框、可选句有快照与高亮；
  5. HTML 预览四类参数错误均 400；
  6. HTML 保存成功：文字精确更新、位置 1..N、pair 集合不变、layout 页结构不变、302 带 `#replace-panel`；
  7. 预览候选中只保存子集；
  8. 未选任何译句被拒且无写入；
  9. 选中译句经删除路由删除 → 400、复核卡标记、同批另一条不被更新；
  10. 预览后直接改文字 → `text_changed` 400 整批回滚；
  11. 预览后新增对照 → `pairs_changed` 400 并列出新增原文；
  12. 预览后修改**无关**译文并新增无关对照 → 保存成功（别处改稿不阻断）；
  13. 伪造 POST 提交被阻断的共用句 → 服务端 `not_eligible` 400 且库不变；
  14. JSON 预览→保存往返（含替换计数）；
  15. JSON 漂移返回 `batch_verification_failed` 与 `text_changed`；
  16. JSON 参数错误；
  17. `seed_demo` 首次播种/二次跳过/`--reset` 重建，且共用译文与 `(3,2)` 分页点符合叙事；
  18. 种子库上完整演示叙事（只勾 1、2 → T2 阻断；勾 1、2、3 → T2 可选 3 处；保存 T1+T2；T3/T4 旧词保留；6 条对照、`(3,2)` 分页、5 句序、2 页排版）；
  19. 种子库上“预览后改稿 T3”JSON 整批退回，T1/T4 未被写入。

全部模块 `python -m py_compile` 通过；既有 43 个测试在改动后始终全绿。

### 4.2 真实 WSGI + 真实 HTTP 实测（gunicorn 23.0.0，2 workers，与 Docker CMD 同参数）

用 `seed_demo.py` 播种 `/tmp/e2e-demo/handout.db`，启动
`BILINGUAL_DB=... gunicorn --bind 127.0.0.1:8011 --workers 2 --chdir /workspace app:app`，
用标准库脚本驱动真实 HTTP（结果日志 `/tmp/e2e-demo/e2e-result.txt`）：

```
== 场景 1：只勾原文 1、2 —— 共用译句 T2 列出但不可勾选 ==   8/8 PASS
== 场景 2：改勾原文 1、2、3 —— 保存共用批次 ==             17/17 PASS
== 场景 3：预览后改 T3 文字 —— 整批 400 且回滚 ==          7/7 PASS
== 场景 4：预览后改无关 T5 —— T4 批次照常保存 ==           8/8 PASS
== 结果：40 项通过，0 项失败 ==
```

关键实测落库结果（场景 2 后）：

- T1 = `可以言说的道，不是永恒的道。`（2 处「道路」全换）
- T2（同时对照 S2、S3 的共用句）= `可以行走的道，不是恒常的道；伟大的道被抛弃时，仁义便出现了。`（3 处全换，只更新一次）
- T3 仍为 `道路生出一，一生二，二生三，三生出万物。`（其原文 S4 未勾选）
- T4 仍含 `天取法于道路，道路取法于自然`（其原文 S5 未勾选）
- `pair` 6 条不变：`(1,1),(2,2),(3,2),(4,3),(5,4),(6,5)`；`page_break` 仍为 `(3,2)`；译文 position 仍为 1..5；`layout.json` 仍为 2 页。
- 保存响应 `302 Location: /doc/1?message=...#replace-panel`，跟随重定向后页面含「已保存 2 条译句…共字面替换 5 处」。

场景 3（预览后用 SQLite 把 T3 改为带「老师预览后改稿」的文字，再经 JSON 保存 T3+T4）：
返回 400 `batch_verification_failed`，`problems` 仅 T3=`text_changed`；T3 保留改后文字、同批 T4 仍含旧词（零写入）。

另对 **HTML 表单失败路径**做了真实 gunicorn 实测（脚本 `/tmp/e2e-demo/html_drift.py`，
渲染证据 `/tmp/e2e-demo/review.html`）：预览勾选 1/2/3 后直接改 T1 文字，表单保存返回 400，
页面顶部红条「整批保存已退回：1 条选中的译句与预览对不上（译文 #1）…」，
`#replace-review` 中仅 `review-target-1` 红色卡片带「需重看」徽章、原因「预览之后这条译句的文字被改过」、
并并列预览时文字/预览结果/当前文字与对照清单；T2 未被更新。

### 4.3 容器启动命令序列实测

本沙箱没有 `docker` CLI 与 daemon（`/var/run` 无 docker socket，也无 root/sudo），
因此无法在此实际执行 `docker compose up`。作为等价验证，按新 Dockerfile 的 CMD 原样执行：

```
BILINGUAL_DB=/tmp/e2e-demo/cmd.db PATH=/tmp/venv/bin:$PATH \
  sh -c 'cd /workspace && python seed_demo.py && exec gunicorn --bind 127.0.0.1:8013 --workers 2 app:app'
```

结果：种子脚本先输出「演示数据已写入…原文 6 句 / 译文 5 句 / 对照 6 条 / 分页 (3,2)」，
gunicorn 2 worker 正常监听；`GET /doc/1` 返回 200 且页面标题为《道德经》双语讲义 · 译词修订演示、
6 个 `source_ids` 复选框齐备。再次单独运行 `seed_demo.py` 输出「跳过…已有 6 句原文…未重复写入」，
证明容器重启/重复启动幂等。Dockerfile 中 COPY 的四个根模块与 `templates/` 均存在，
新增代码仅依赖 Flask 自带的 markupsafe，未新增 requirements。

## 5. 在有 Docker 的环境演示（交付步骤）

```bash
cd /workspace
docker compose up --build        # 首次启动会自动幂等播种演示讲义
# 打开 http://localhost:8000 ，点页眉「→ 按句勾选，更换译词」或滚动到该卡片
```

推荐演示脚本（与测试/实测一致）：

1. 旧词填 `道路`、新词填 `道`；只勾「原文第 1、2 句」→ 生成预览：
   译文第 1 句可选（2 处）；译文第 2 句是与原文第 3 句共用的译句，显示琥珀色「不可勾选」
   并列出未勾选的原文第 3 句。
2. 追加勾选原文第 3 句 → 重新预览：译文第 2 句变为可选（3 处）；取消不想保存的句子。
3. 保存 → 绿色成功提示，页面排版/页码不变；句子清单中只有所选译文改为「道」。
4. 再做一次预览（如勾原文 4、5），在「句子清单」或数据库里改动/删除某条选中译文后点保存：
   整批 400 退回，对应句子红色「需重看」，其余句子不变；重新预览即可。
5. 如需干净环境：`docker compose exec web python seed_demo.py --reset`（或
   `docker compose down -v` 后重新 `up`）。

## 6. 余项与说明（诚实清单）

- **未在本沙箱实际运行 Docker Compose**：环境无 docker CLI/daemon 且无 root；
  已用相同 Python 依赖版本（Flask 3.1.3、gunicorn 23.0.0）、相同 gunicorn 参数与相同
  「seed → gunicorn」命令序列完成等价实测。`docker-compose.yml` 本身未改动，
  镜像构建所需文件齐备；建议交付环境首跑一次 `docker compose up --build` 做最终确认。
- **未做浏览器截图/Playwright 录屏**：沙箱无浏览器；UI 正确性由 Flask 测试客户端的
  HTML 断言、真实 gunicorn 的 HTTP 往返与保存的渲染 HTML 证据（`/tmp/e2e-demo/preview1.html`、
  `preview2.html`、`review.html`）支撑。页面为纯服务端渲染 + 极少量渐进增强 JS，
  禁用 JS 时全部表单流程仍可用（全选按钮仅为便利）。
- **快照为表单携带的无状态快照**（未引入服务端 preview token/新表）：契合现有应用
  无会话密钥、单文档本地工具的架构；保存校验以数据库实时状态为准，快照被篡改时会因
  自洽性/对照集合/勾选集合校验被拒。若未来要多用户并发或审计，可再加 `replace_preview`
  表与签名 token。
- **应用本身没有“编辑句子文字”的既有入口**（基线只有增/删/对照/分页）；“预览后改稿”
  在测试与实测中通过既有删除路由和直接 SQLite 改稿模拟，覆盖了规格要求的三类漂移
  （删除、文字改、对照改）。如后续需要老师在 UI 内直接润色译文，可另加句子编辑功能，
  本批次核对机制天然兼容。
- Git 工作区保留任务归档时的索引状态（基线文件在索引中为 staged deletion、工作区为
  untracked 副本）；本次未执行 commit（用户未要求）。所有改动均在 `/workspace` 工作树中。
- 演示种子数据仅在容器启动命令中**幂等**写入空/无句库；对已有讲义（含评测自建数据）
  不会覆盖或清空，手动 `--reset` 才会重建。
