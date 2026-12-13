# 数据与迁移

## 表结构约定

- 主键 UUID，`sa.Uuid` 类型，跨数据库可用。
- 时间用 `TIMESTAMPTZ`，存 UTC。取回后比较前用 `app/core/timeutil.py` 的 `as_utc`，sqlite 不带时区。
- 灵活结构用 JSON，PostgreSQL 下自动变 JSONB。
- 计划执行日期用 DATE，不用时间戳，避免时区导致跨天。
- 字符串列宽要按真实取值定，别凭感觉写。`file_assets.mime_type` 曾是 `varchar(64)`，而 Office 三件套的标准 MIME 是 docx 71、xlsx 65、pptx 73 字符，上传一律在 Postgres 上报 `value too long for type character varying(64)`。这个 bug 藏了很久，因为**测试库是 SQLite，SQLite 不校验 varchar 长度**，上传 docx/pptx 的用例在本地全绿，只有跑到生产库才炸。凡是定长字符串列，写完先算一遍最长合法值；实在要卡长度，就补一条直接断言列宽的用例（`tests/api/test_report_records.py::test_mime_column_fits_office_types`）。

## 历史不可覆盖

- `risk_assessments.profile_snapshot` 保存评估当时的档案快照。报告读快照，不读当前档案。
- `health_plan_versions` 只增不改。任务随版本复制。
- 报告 `content_snapshot` 保存生成时的完整内容。

改报告或评估逻辑后，老报告内容不能变。验证方式：生成一份报告，改档案，再读报告，内容应保持一致。

## 档案写入

- 会话依赖 `db_session` 只负责 yield，请求结束不回滚也不提交，所以 service 必须自己 `commit()`。`profile_service.patch_profile` 曾经只有 `flush()`，结果是前端提示「档案已更新」、数据库里什么都没变，刷新后又回到旧值。新增写接口时先确认落在哪个 service，再看那个 service 有没有 commit。
- `ProfilePatch` 用 `model_dump(exclude_unset=True)` 拿改动字段，这已经能区分「没传」与「传了 null」，因此不要再加 `value is not None` 过滤。加了之后清空生日、职业这类操作会被当成没传，接口返回 200 但值不变。
- `lifestyle` 是 JSON 列，写入是合并语义。子键传 `null` 表示删掉这个子键，整体传 `null` 表示不动。前端必须把五个子键每次都给全，漏传等于那项删不掉。
- 空保存不递增 `profile_version`。版本是历史评估快照的锚点，只在真的改了字段时才加一。
- 前端 `buildProfilePatch` 与后端 `patch_profile` 是同一套语义的两半，改一侧必须同时改另一侧，否则出现「点了没反应」或「清不掉的字段」。

## 业务日期

- 判断「今天」一律走 `app/core/timeutil.py` 的 `business_today()`，不要用 `date.today()`。容器默认 UTC，东八区凌晨 0 点到 8 点这段时间两者差一天：任务提醒生成给前一天、打卡日期落到前一天、当日任务列表为空。
- 前端对应用 `src/utils/datetime.ts` 的 `localToday()` 与 `localDateTimeInput()`，不要用 `toISOString().slice(0, 10)`，那是 UTC 日期。
- 固定偏移 +8，不用 `ZoneInfo("Asia/Shanghai")`。中国没有夏令时，且 `python:3.13-slim` 不保证装 tzdata，缺了会静默退回 UTC。
- 时间戳仍存 UTC（`TIMESTAMPTZ`），只有「算哪一天」这件事按业务时区走。

## 指标来源与质量

- `health_metric_records.source_type` 区分 manual、wearable 等来源，`measurement_context` 只记设备类型与来源。
- 质量状态只有一处真相：`health_metric_records.quality_status` 列。取值 `valid` 人工录入与确认后的体检解析结果、`pending` 未核验的设备读数、`verified` 已核验、`rejected` 已判废。禁止再把状态写进 `measurement_context`，2026-11-05 之前就是两份真相并存，谁按列过滤都会把 pending 数据当成已验证。
- 设备读数只有在 `quality_status=verified` 时才允许进入评估快照，其余只进指标表。
- 过滤点在 `app/repositories/health.py::latest_metrics`。绕过它取最新值就会让手环估算顶掉用户手动录入的测量。
- `POST /tracking/metrics` 的 `context.quality_status` 会被校验，非法值返回 `INVALID_HEALTH_DATA`。这一栏来自请求体，不校验等于允许往状态列写任意字符串。
- `POST /tracking/metrics/batch` 批量录入同一测量时间的多条指标，`items` 上限 20、空数组拒 422。整批先校验再一次性落库：任一条质量状态非法或数值超范围，整批不写，不留「前几条写进去、后一条报错」的半截数据；同批重复指标只保留最后一条。
- 可穿戴适配形状统一在 `app/integrations/wearable.py`；华为云侧 OAuth 与采样读取在 `app/integrations/huawei_health.py`，其他厂商仍只保留接口形状。
- 华为绑定存 `wearable_bindings`，一个用户对一个厂商一条，唯一约束 `(user_id, provider)`。access/refresh token 必须加密存 `access_token_enc` / `refresh_token_enc`，密钥由 `JWT_SECRET` 派生；禁止明文落库、写日志、进审计或返回前端。
- OAuth state 存 `wearable_oauth_states`，只存 `sha256`，10 分钟过期，用过即删。禁止把带用户身份的 JWT 放进查询串。
- 同一指标同一测量时间的设备读数只入库一次，去重点在 `wearable.ingest`。

## 资料解析

- 报告记录 `report_records` 是用户自建的原件归档袋，与系统生成的 `health_reports` 分开：前者只是用户上传体检单、影像报告、医生资料的容器，不参与评估；后者是只读快照。`file_assets.report_record_id` 为空表示还没归档，可挂进任意一条本人记录；已归档到另一条记录时拒绝重复归档。
- 上传入口在报告记录详情页；个人中心不再保留体检资料与历史报告两块，避免同一份文件有两个入口、两套状态。
- **上传与解析分开，别再串回一个请求。** `POST /reports/records/{id}/files` 与 `POST /profiles/me/documents` 只做准入与落盘，立即返回 `parse_status='pending'`，不做任何模型调用。一份 PDF 走多模态 + LLM 结构化实测要三十秒，串在上传里浏览器会先超时，用户看到「上传失败」但文件早就落盘了，重复传还会在库里积一堆。
- 识别是显式动作：`POST /reports/records/{id}/files/{file_id}/parse`（资料走 `/profiles/me/documents/{id}/reparse`）。这是唯一会调模型的入口，结果写 `file_assets.parsed_payload`，`parse_status` 取值 `pending`、`parsed`、`unsupported`、`failed`。
- 报告记录的分析是第二步，不是上传的附属动作：`POST /reports/records/{id}/analyze` 汇总该记录下所有已识别字段交给模型，结果落 `report_records.ai_analysis` + `ai_analyzed_at`。分析结果必须保留，页面只读不重算——重跑模型既慢又贵，同一份资料还会前后不一致。
- 一条记录下没有任何已识别文件时，`analyze` 直接拒绝并提示先识别，不拿空数据跑模型产出一段「资料不足」的废话。
- 重新识别单个文件不会清掉已有分析：分析是记录级快照，只有用户点「重新生成分析」才变。`DELETE /reports/records/{id}/analyze` 只清分析，文件与识别结果不动。
- 体检资料上传后立刻解析（旧口径，已被上面替换）。历史数据里 `parse_status` 为 `parsed`/`unsupported`/`failed` 的文件不受影响。
- `file_assets.admission_status` 记入库前的准入校验结果，通过写 `passed`。校验内容是扩展名白名单、单文件大小上限、文件头签名与扩展名一致，**不做病毒扫描**，列值不要写成 `verified` 之类让人误以为杀过毒。被拒的请求在写盘前就抛错，库里不该出现失败态。
- 扩展名白名单：PDF、Word(docx)、PPT(pptx)、Excel(xlsx)、JPG、PNG、WEBP。旧版二进制 doc/ppt 不在白名单，直接拒绝——它们与 docx/pptx 的文件头签名不同，靠扩展名蒙混不过去。
- 识别结果只写 `file_assets.parsed_payload`，用户逐项确认后才写 `health_metric_records`，来源记 `document`。跳过确认直接入库会让认错的数字顺着评估链路放大成错误风险等级。
- 文本类（PDF/Word/Excel）直读文字层；PDF 没有文字层或直接上传图片时，经多模态云模型转写文字，再交 LLM 结构化。模型不可用时记 `unsupported` 并保留原件，不用模型猜字段。
- 命中值必须落在 `app/tools/metrics.py` 的取值区间内，超出即丢弃。报告用 mg/dL 时按指标系数换算，换算后再校验区间。
- 同一编码在一份报告里出现多次时按原文位置取最靠前的一条，其余留给用户看原文自行判断。
- 重复确认同一份资料不会产生重复记录，测量时间取文件上传时刻，去重点在 `file_service.apply_extracted`。
- 盘上文件先于库行写入，所以 `save_upload` 的 `commit()` 必须包 try：入库失败要 `rollback` 并 `unlink` 刚落的文件。早先没包，docx 因 MIME 超长入库失败时在 storage 里留下一份没有库行引用的孤儿文件，用户看不到也删不掉。
- 下载必须带原始文件名。`FileResponse(path)` 只传路径时浏览器按磁盘上的随机哈希名存盘，用户拿到 `58f35a62....docx` 认不出是什么；走 `FileResponse(path, media_type=..., filename=asset.original_filename)`，中文名由 Starlette 按 RFC 5987 编码成 `filename*=utf-8''...`。

## 周期总结与阶段报告

- `tracking_summaries` 按 `(plan_id, period_end)` 唯一。一个计划的一个周期只留一份总结，重复生成走已有记录。
- 只有周期结束日不晚于今天的计划才允许生成报告。周期没结束就算完成率，数字会误导人。
- `cancelled`、`pending_review`、`superseded` 的计划不生成周期报告，没有可解释的执行周期。
- 报告内容由 `app/agents/report.py::build_tracking_report` 生成，落 `health_reports.content_snapshot`，`report_type=tracking`，`tracking_summary_id` 指向总结行。
- 完成率口径与页面一致，都走 `tracking_service.summary`，不另算一套。

## 迁移

- 所有结构变更走 Alembic，`backend/migrations/versions`。
- 生成命令：`alembic revision --autogenerate -m "说明"`。
- 生成后人工检查：JSONB 变体是否正确、索引是否遗漏、是否有意外删表。
- 本地验证升降级都要跑：`alembic upgrade head`、`alembic downgrade base`、再 `upgrade head`。
- 演示库不允许手工改表。

## 演示数据

默认全部为模拟数据。不要导入真实体检报告。
演示账号通过注册接口创建，不在代码里内置固定密码。

## 报告记录的 AI 分析（补充）

- `report_records.ai_analysis` 存分析结果，`ai_analyzed_at` 存生成时间。两者都为空表示还没生成过。
- 分析请求 `POST /reports/records/{id}/analyze` 只读 `file_assets.parsed_payload`，不碰原件，也不再跑识别。
- 分析被清掉（`DELETE .../analyze`）时只清这两列，文件、识别结果、已写入指标表的值都不动。
- 重新识别某个文件不会清分析：分析是记录级快照，只有用户显式点「重新生成分析」才覆盖。这样用户先看分析、后补传资料时，旧分析不会凭空消失。
- 分析提示词在 `app/services/report_analysis_service.py::_SYSTEM`，与评估链路同口径：不给诊断、不写剂量、异常提示就医。模型返回结构不合法时退化成 `{"summary": 前200字, "sections": [], "raw": 原文}`，不把畸形 JSON 抛给前端。

## 知识库扩充与向量同步

- 知识库在 `knowledge/*.md`，带 YAML 元数据头（`source_id`、`title`、`issuing_org`、`dimensions`、`original_url`、`license_note`）。`source_id` 必填，缺失会让整篇被跳过并留日志。
- **引用必须可查**：`original_url` 指向真实文件，`license_note` 写明摘录来源与版权说明。不要编造未核实的数据或链接——宁可写「属实践参考」也不要伪造出处。
- 加载器只扫顶层 `*.md`（`KeywordRetriever._load`、`VectorRetriever._index`、`knowledge_service`），新资料不要放子目录。
- 一项资料里的一级标题（`##`）会被切成一个 chunk，`chapter` 取标题行。章节正文少于 20 字会被丢弃，写短章节等于自动作废。
- **向量索引要增量同步**。原先是 `if collection.count() == 0: _index()`，容器重启时 collection 里已有旧数据，判断直接跳过，新加的资料永远进不了向量那一路，只有关键词能召回。现改为 `_sync()`：按 `source_id` 比对磁盘与 collection，缺的补进去，已有的跳过（`chroma_client.py`）。
- 后台改过文件后用 `reload_retriever()` 整表重建（`refresh()`），因为同一份资料里删掉某节的情况靠 source_id 比对是查不出来的。

## 餐食依据的筛选口径

`_is_dietary` 判断一句话能不能用来配菜，满足任一条即可：

1. 含具体数量（克、毫升、份、碗）；
2. 含明确的烹饪指令（定量、限制、少油、少盐、优先、增加、适量、减少）。

早先只认「含数字」，导致「主食定量、粗细搭配」这类能直接落到菜谱的句子被全部过滤，控糖与减脂方向的依据召回为空。纯安全性表述（不能代替药物、咨询医生、停药、就医）必须排除——那属于评估链路该说的话，混进菜谱提示词会把「逐日三餐」挤掉。

## 知识库 source_id 必须全局唯一

`chunk_id` 由 `source_id#序号` 组成。两个文件用同一个 `source_id` 时，chunk_id 冲突，向量库只会保留其中一份，另一份静默丢失。

批量新增资料后必须查一次重复：

```python
from collections import Counter
ids = [read_metadata(p)["source_id"] for p in Path("knowledge").glob("*.md")]
[p for p, n in Counter(ids).items() if n > 1]
```

本轮扩充就出现过四对冲突（`KB_CN_GASTRIC_2024`、`KB_CN_HEALTH_LITERACY_2024`、`KB_CN_MEDICATION_SAFETY_2024`、`KB_CN_HYPERTENSION_2024`），新文件沿用了旧文件的 ID。给新资料起 ID 时先 grep 一遍确认不存在。

## 章节标题要能承载检索词

关键词检索的打分包含 `chapter`（`##` 标题）。标题写得太泛（「核心症状」「定义」）时，同一批词会被无关资料抢走。

实例：查「抑郁 早期表现」时，肝硬化与牙周病的章节因为含「识别/表现」而排到前面。把标题改成「核心症状：抑郁的早期表现与识别」后正常命中。

给重要条目的章节标题带上主题词（疾病名 + 症状/场景），不要只写「概述」「原则」。
