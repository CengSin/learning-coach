# 项目状态与记录约定

## 一项事实一个来源

| 职责 | 默认权威文件 | 更新时机 | 生成视图 |
|---|---|---|---|
| 目标、预算、学习偏好、模块路线 | data/course.json | 用户调整或周期复盘 | plan.html |
| 当前进度、证据、复习队列、每日活动、周期 | data/progress.json | 收尾时 `record.py commit` 合并日志，再更新叙述字段 | 学习上下文.md、首页、下次小纲、周期复习页 |
| 课中出题、讲解、作答与复述的原始记录 | records/class-log/YYYY-MM-DD.jsonl | 课中每轮用 `record.py log` 追加，不改写 | 证据出处；commit 后进入 progress／questions |
| 当前场次计时 | data/session.json | 每次教学回复前及暂停／结束 | 学习计时.md |
| 资料、目录、页段与页码问题 | materials/catalogue.json | 初始化、解析与核验后 | plan.html 的资料目录 |
| 题目来源与曝光 | data/questions.json | 收录、展示、提示与作答 | 首页资料状态与题库状态 |
| 当日知识与真实错题原文 | records/YYYY-MM-DD学习要点、错题总结以及注意点.html | 按保存约定 | 首页最新入口 |
| 已被替代的计划和过程证据 | history/（旧项目可沿用 archive/） | 迁移或归档 | 历史资料入口 |

生成文件注明数据来源与生成方式。直接编辑生成文件会被覆盖，更新事实应先改对应 JSON。保留用户原答案和证据出处，不能只为满足页面显示而推断事实。skill 文件及模板不存放本课程的具体学习状态。

## 数据字段

- course：schema_version、id、title、goal、timezone、target、time_policy、profile、save_policy、cycle、modules、stages、daily_plan、planning、responsibilities，可选 ocr_policy（成本策略、资料范围、单批准备上限、费用上限）。`planning` 记录状态（needs_input／provisional／active）、内部截止日、依据、版本、生效日、修订摘要及容量缺口；`stages` 与 `modules` 各有 planned_start／planned_end，保留可选 baseline_start／baseline_end；模块主线实际结束时可记 actual_mainline_end，剩余复习项另存。`daily_plan` 每日一项，含 date、minutes、module_id（可空）、focus、outcome、sources；休息日 minutes=0 并明确 focus。计划日期、目标分数和预计时长不是已取得的事实。模块可同时标进度与资料核验状态。旧项目缺这些字段时先标待规划，迁移不推造日期。
- progress：schema_version、updated_at、current（阶段、小结、未完成、下一次入口）、knowledge（id、title、evidence_history、review_status，可选 legacy_summary）、review_queue、mistakes、days、periods、next_session、maintenance。days 的 duration_seconds 允许 null，表示未知，不用预算补齐。若后来补记了可靠场次，duration_seconds 为已确认部分之和，has_unknown_duration=true 保留其他未知部分，视图两者同时展示。维护活动不进入 days。
- session：id、status（idle／running／paused／ended）、started_at、budget_seconds、deadline_at、pauses、last_checked_at、ended_at、finish_reason、notice_points_seen，可选 closing_windows、review_only、daily_budget_check。本场窗口固定在场次中，加时不重置。预算检查保存具体分钟、累计与覆盖依据；extensions 保留每次加时的检查。时间用含时区 ISO 8601；状态 ended 的核时不产生新的学习时间。闭合场次同时归档进 progress.sessions，以 id 幂等更新。
- catalogue：schema_version、sources。每个来源有 sha256、page_count、toc_pdf_pages、toc、verified_ranges、pending、ocr，可选 parsed（directory、status、manifest）。toc 条目保留 title、printed_start、pdf_start（未知为 null）、verified；目录已读与正文未读分开。
- questions：schema_version、items。id 唯一；provenance、source、answer_source、verification、knowledge_ids、exposure 必须明确。批次未知不推造。

`time_policy.end_mode` 可选 `windows`（默认，按提前窗口收束）或 `deadline`（截止前持续教学，到点收尾）。开场保存本场 `session.end_mode` 与 `closing_windows` 快照；deadline 的本场窗口均为0，不读取课程的提前窗口。旧场次缺模式时沿用原窗口，不因后来课程配置变化改写历史；本场覆盖只在 start 时用 `--end-mode`，不自动迁移真实课程。

### 近期每日简纲的学习单元

- `course.daily_plan[].units` 可选。用已排序的数组保存 `kind`、`title`、`minutes`、`goal`、`stop_when`，可加 `source` 标注资料或旧证据。`kind` 取 `new`（新授）、`practice`（应用练习）、`review`（复查）、`assessment`（阶段验收）或 `reserve`（机动与衔接）。`reserve` 用 `goal` 说明用途，可省 `stop_when`。
- 明确排出整日各段的估时，合计等于 `daily_plan[].minutes`。新授的 `knowledge_id` 对应细到该教学成果的稳定 ID，未来实际记账也使用同一 ID。每个目标只排一次新授，发现已覆盖便更新剩余日程。可填写 `topic_id` 对应深度额度；跨主题应用或阶段验收可按活动整体排时间。
- 有 `next_session.planned_date` 时按此日期匹配每日简纲。有结构化单元时，`schedule.html` 和下次小纲读取同一份 `units`；`next_session` 补充教学资料、题目、关键事实和照常使用的深度额度。`depth_plan.overhead_minutes` 表示衔接、收尾等非主题耗时。课程原有的简纲和 `next_session.segments` 仍可用于未启用单元的日期。
- 校验核对单元时间、目标和新授 ID。若未来新授的同一知识点已有更早的讲解或独立作答、保持、迁移证据，会提示对照原记录更新计划。

### 教学校验的兼容扩展

字段和资格详见 [accuracy.md](accuracy.md)，保留现有 schema_version，采用可缺省的新增字段：

- next_session.key_facts、progress.pending_checks：每项 content、basis、location，仅需关联时加 id；前者备课、后者保留课后待查事实。next_session.connections：每项 prior_knowledge、similarities、limits，无合适关联可空列。
- questions.items[].independent_check：仅 method、result；方法“工具复算”“另一种解法”“对照教材解析正文”或“对照教材原页／官方答案”。前两种可用中英文冒号附说明；两种资料方法必须在冒号后写资料名及章节／页码，或题目和答案出处，缺少时警告且无掌握判定资格。清晰、完整且可追溯的解析段落可用“对照教材解析正文”，实际原页／官方答案核对使用另一标签；具体触发与复用规则见 materials.md，不为获得原页标签例行看图。目录或有未决疑点的正文不算有效核验。“另一种解法”仅用于可独立求解的计算或推理题，概念题优先对照资料。结果仍为“一致”“不一致”或“待核对”，四种方法合格且结果一致时资格相同。改变答案相关条件的改编题用 adapted=true。
- 新 evidence_history 作答事件和新 mistakes 带 assessment：mode、without_explanation，题目作答另填 question_ids；闭卷复述用 recall_gaps 列遗漏或错误的关键事实，不存长文本。既有 summary 简写结果，纯复述无题目时不要求关联 ID。
- 只在新错题或 reasonable_disagreement=true 的合理分歧记录中要求 assessment.grading_check，字段仅 method、result。普通批改不要求此记录。

项目中最早出现 assessment 的日期之后，缺少 assessment 的作答事件和错题视为漏填，校验给 MISSING_ASSESSMENT 警告，须依据实际作答补写 assessment，不计入历史；该日期当天及更早的缺失记录仍按历史处理。项目中尚无带 assessment 的记录时，不触发该警告，缺失记录仍按历史处理。讲解事件不要求 assessment。不按题目标题推断是否采用新规则。

历史记录展示“历史记录，未按新规则核验”；不批量补字段、不改原结论，也不改变原复习队列、到期日期和复查状态。旧资料中的笼统验算说明不能自动转换为复算记录。后续实际复查再追加符合新规则的事件即可接入，无需批量迁移。

新记录缺资格时保留练习事实，不替换已有有效或历史结论。掌握依据构成只对新规则下有效实际作答关联的题目去重统计，纯讲解、历史未核验和无复算资格的自编练习不入分母；空样本显示“无可统计依据”。

knowledge 不再用一个自由文本状态覆盖各类证据。向 evidence_history 追加事件，字段为 id、dimension、status、date、summary、source；id 在该知识点内唯一，date 为项目时区的 YYYY-MM-DD，source 指向存在的真实记录。维度与状态：

| dimension | status |
|---|---|
| 讲解 | 已讲解 |
| 作答 | 提示后正确、独立正确、当场订正、未通过 |
| 延迟保持 | 隔日正确、未通过 |
| 迁移 | 迁移正确、未通过 |

延迟保持事件另有 baseline_id，引用同一知识点中更早学习日的基线事件；同一天复查不能标为隔日。迁移指改变输入或条件后的实际验证，可以发生在当天。页面分别取各维度按日期排序的最新事件，同日以追加顺序为准，完整事件仍可展开，不把这些维度排成单一等级。

review_status 独立记录待复查／待隔日检查／已安排／已完成，未登记可省略或为 null。“当场订正”与“待隔日检查”可同时保留。尚无证据且无历史摘要时显示未学，可保留 status="未学"；其余新结论只写事件。不能用运行脚本、计划题目或阅读资料代替作答证据。

接入旧项目时，先备份，再运行 `render.py --root . migrate-knowledge`：原 status／evidence／last_verified／source 原样移入 legacy_summary，旧状态中已明确的待查事项转入 review_status，不新增验证事件、不改学习日和场次。旧摘要继续展示，后续从原始记录逐项补全真实事件，不凭旧摘要推造基线。该迁移可重复执行。

mistakes 保留 original、correction、historical_note、latest_note、latest_date、review_status、evidence、period。旧错题的历史注记不是当前结论，较新的验证应写入 latest_note。

## 用户解析文件的导入状态

parsed.directory 默认 `materials/parsed/<资料ID>/`；status 为 awaiting_files／pending_import／imported／partial／needs_review，表示最近检查结果，不代替实际扫描。尚无文件时 manifest 为 null，不生成假导入记录。导入后在该目录保存 Agent 维护的 import-manifest.json，catalogue 只引用清单，不重复逐文件进度。

导入清单记录 source_id、source_sha256（无原 PDF 时为 null）、imported_at、origin（用户提供；工具或模型版本未知就标未知）、files（相对路径、sha256、用途）、entrypoints、chapters（标题、正文文件与标题锚点／行范围、pdf_start／pdf_end）、assets、issues。PDF 页序未知填 null，并区分书内页码；不能从文件名编号直接断定页序。文件指纹不包含 Agent 自己生成的清单，避免每次检查都误判变化。导入文件与配套素材保留原始层级，Agent 不覆盖原始结果。

接续检查用 `scan_materials.py` 比较实际文件与既有清单，包括根目录和未登记子目录；检查脚本只读。无变化不改导入时间和既有核验结论；有变化由 Agent 更新对应文件的章节／页码映射及受影响核验状态，保留用户原稿。

能用的正文先索引，缺图、缺页或不明页码写入 issues，必要时用 partial／needs_review；imported 只表示已接入，不宣称全文核验。用户无需创建元数据。读取入口和触发时机见 [materials.md](materials.md)。

## OCR 任务与缓存

实际执行时在 `materials/ocr/<任务ID>/manifest.json` 保存任务，catalogue.sources[].ocr 仅登记后端配置状态与任务清单相对路径，不手写第二份逐页进度。未执行时无需生成假任务或批量空记录。完整约定见 [materials.md](materials.md)。

任务字段：id、sources（id／sha256／目标页序）、backend、model_version、parameters、billing（计费方式／估算依据／费用上限／币种／实际费用或待确认）、authorization（覆盖的任务与费用范围）、resource（专用或共享／释放方式／实际释放结果）、status、started_at、ended_at、output_root、pages、issues。

pages 中每页记录 source_id、source_sha256、pdf_page、processing_status、output_path、output_sha256、assets、attempts、error，以及独立的 verification（pending／verified／needs_review、method、checked_at、issue）。输出使用任务目录内的 `pages/<资料ID>/pdf-0001.md` 等稳定路径；多页输出也必须能定位原页。任务状态支持 planned／sampling／running／partial／completed／failed／stopped；有失败页时用 partial 或 failed，不用 completed 掩盖缺页。processing_status=extracted 仅说明输出已保存，不代表内容正确；需要查原页的页用 needs_review 并保留输出。

跨任务复用时比对原文件指纹、后端／模型／参数和输出指纹，引用旧输出，不靠改名重跑。用户导入结果也建来源映射，无法确定页序的标待定位。正文知识核验继续写 verified_ranges，用户已学继续写 progress；不可用 OCR 页数推导学习百分比。费用或释放结果未知时保留未知。

## 每次与周期

考试导向课程可渐进启用`course.depth_policy`与`next_session.depth_plan`，结构与约束见[depth.md](depth.md)。前者是大纲动词/对象映射、父预算和主题额度的唯一来源，后者只保存本次选项及原日志提取的已投入快照。既有无此字段的记录继续兼容，不追填旧课时间、题数或掌握。实际投入仍以课堂日志和计时为准；维护阶段不为演示新字段而改真实课程。

每次开课生成 next_session 小纲，标计划日期或“下次开课时确认”；不要填不存在的起点。分段的实际结果独立保存，不把计划内容记入已学。对照资料页段标明已核验、目录定位、待正文核验。

复习队列按到期、反复错误、提示依赖和延迟保持待查排序。周期末的最后一个计划学习日，使用当天预算安排错题与混合迁移；未上课则标待安排，移到下一次。复盘日期优先取 period.planned_learning_dates 的最后一天，其次按 course.cycle.planned_weekdays 推算（0为周一），均未设置才使用 review_weekday；空计划显示待安排，不伪造出席。下次小纲与复习页显示日期和顺延提示，不自动开课。周期快照在确实执行复盘后生成，周期未结束不能写“已完成周期复盘”。错题归档不抹除最新结果；正确后逐步降低频率，保留必要的跨周期混合检查。

周期视图显示周期日期、目标、实际活动、可靠时长与未知时长天数、最新错题状态、尚未完成、复习计划和下周期调整。实际错题每天更新，不等周期结束才保存。脚本可汇总事实，教学取舍由 Agent 根据证据判断。

实际完成复盘后给对应 period 写入 review_completed_at 和 review_evidence（项目内真实复盘记录路径），运行 `render.py --root . snapshot-period --period <周期ID>`。脚本在 records/periods 保存独立JSON与HTML快照，拒绝覆盖已有快照；未完成复盘时拒绝生成完成快照。snapshot.generated_at 为真实生成时间，state_basis="generation_time"：保存生成时看到的最新验证状态，包括周期结束后的更新。学习日仅含本周期，错题含周期结束前发生的历史条目，并区分本周期新增与带入历史；不是“截至周期末的结论”或“本周新增错题全集”。

## 每日 HTML

在课程约定要求或用户明确要求保存时创建。文件名、title、h1 统一为 `YYYY-MM-DD学习要点、错题总结以及注意点`，使用对应学习日期与项目时区。修改已有记录直接更新原文件，保留正确内容和历史原答。

用 `render.py --root . daily --date YYYY-MM-DD --content <正文片段>` 生成，Agent 只写正文片段，不手写整页 HTML。已有记录页需要整体替换时，先把原页仍然正确的内容并入片段，再加 `--replace`。脚本套用 assets/daily-record.html，生成目录和锚点，并在片段中没有 `id="mistakes"` 章节时自动汇总当天 mistakes 的原答、订正和复核。内容按实际发生填写，可省略没有内容的章节。包括实际用时、知识连接、关键适用条件、真实错题原答／订正／原因／最新证据、记忆办法和未作答复习题。补充解释、未答题和模板示例不能算新增作答。编码题说明位宽和编码类型。红色突出规则与订正，同时保留文字说明。

左侧目录链接到主章节和适合导航的小节；答案用 details 折叠；单文件无外部依赖，HTML／CSS／JS 无源码注释。窄屏与打印样式由模板提供，生成后不另做浏览器截图或多端布局验收，用户要求时才检查。

## 生成和检查

运行 `python3 <skill>/scripts/render.py --root . build` 刷新所有视图；运行 `python3 <skill>/scripts/validate.py --root .` 检查数据、验证日期、链接、锚点、时间、题目状态和生成文件新旧。原解析稿的辅助断链以 warnings 和 material_issues 报告，必要图片缺失仍为错误；核心页面与记录断链始终为错误。维护迁移可用 `--strict-materials` 将全部原稿断链提升为错误。发现影响题干、公式、图表或答案依据的问题，Agent 将受影响范围标 needs_review，暂不用于判题。`--quick` 跳过全文指纹和原解析目录，并在报告标出未检查范围。计时脚本自动同步生成视图，课堂状态直接取自session而不手写另一份；较长的每日HTML整理安排在课后。

点图根据 days 的真实学习日聚合，已知时长着色，未知时长使用独立样式与文字。未记录日期写“无学习记录”，不能断言用户没学。点图与知识点状态分开显示。首页提供配置与原文件链接，Markdown 以可展开正文显示；PDF 直接阅读。

## 清理与迁移

先清点文件、保存外部临时备份和内容指纹，确定调用关系，再移动资料与记录。删除纯生成重复视图可重建；真实作答、独立每日记录和资料原件保留。过时方案移入 archive 并加“历史资料，非当前安排”说明。迁移后检查所有本地链接、每日记录文本和 PDF 指纹，不把旧文件中的过期待答项带回当前状态。
