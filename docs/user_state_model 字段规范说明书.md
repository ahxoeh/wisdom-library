``

# user_state_model 字段规范说明书

## 本版说明

这是在 v0.18 基础上、结合《「文心」客户端混合架构 — 三维度专项性能与容灾审查报告》（AI审查1.0）与《客户端混合架构与工程落地规范 v1.2》进行的工程与数据规范闭环修订。本版共处理 5 处数据资产安全、事务并发防线与跨文档版本协同：

1. **【快照写入与趋势重算事务原子性闭环】** 一节与三节明确：在 Room 数据库层，`user_state_snapshot` 插入、14 天窗口快照查询、`EmotionTrendCalculator` 趋势计算与 `emotion_trend_cache` 覆写必须整体包裹在 Room `db.withTransaction` 事务内；同时在 SQL 覆写层引入 `WHERE user_id = :userId AND updated_at <= :nowMs` CAS 乐观锁版本控制，彻底杜绝高频并发提交下的 Lost Update 丢失更新与物化缓存逆序覆写。

2. **【用户收藏心迹资产保护（NO_ACTION）】** 五节 `favorite_record` 明确端侧 SQLite/Room 外键约束规范：针对 `content_id` 关联 `content.id`，外键删除策略由物理级联 `CASCADE` 明确调整为 `ForeignKey.NO_ACTION`，杜绝内容库运营批量下线/删除内容条目时误将用户历史收藏的心迹数据物理删除。

3. **【云端降级空值防御与映射兜底】** 一节说明补充①补充 DeepSeek 超时（>3s）或网络异常时的降级映射标准：`distilled_text` 降级为 `raw_text`，`inferred_tags = emptyList()`，`current_need = null`；`inferred_valence` 优先取 `mood_slider_value` 的映射值，若无滑块输入则在调用层显式兜底为 `0`（中性），确保下游打分公式平滑过渡、零崩溃。

4. **【Query 向量异常与快照向量解耦】** 九节 `snapshot_embedding` 明确：当智谱 Embedding API 超时或网络异常导致生成失败时，不生成本表记录，推荐引擎自动降级为宽表粗筛（`fallbackWideCandidates(limit = 300)`）走本地规则精排，不阻塞快照主表写入。

5. **【全篇版本引用升级】** 同步更新全篇引用的关联规范文档至最新定版版本号（对齐《产品说明书》v0.13、《global_wisdom_library 字段规范说明书》v0.16、《recommendation_engine 设计说明书》v1.15 及《客户端混合架构与工程落地规范》v1.2）。

除以上五处，受控词表、字段结构、冷启动判定与状态机核心流转规则与 v0.18 完全一致。

## 一、user_state_snapshot（即时状态快照表）

| **字段**               | **类型**                                                       | **必填**                                                                       | **说明**                                                                                                                                                                                                                                                                                                                                                                                             |
| ---------------------- | -------------------------------------------------------------- | ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `snapshot_id`          | 字符串（UUID）                                                 | 是                                                                             | 唯一标识<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                 |
| `session_id`           | 字符串                                                         | 是                                                                             | 同一次打开App产生的多条快照共享同一个 session_id（比如先选了心情滑块、又追加一段自由文字），用于把同一次交互串联起来分析<br><br><br>                                                                                                                                                                                                                                                                 |
| `created_at`           | 时间戳                                                         | 是                                                                             | 记录时间<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                 |
| `input_type`           | 枚举（keyword / freeform_text / mood_slider / system_trigger） | 是                                                                             | 这次输入的形式。system_trigger：当 book 推荐由 emotion_trend 触发（而非用户当次心情输入触发）时，也应该生成一条快照，input_type 记为 system_trigger，并关联该 book 的 content_id，保证心迹记录里能看到"哪天系统主动推了哪本书"。system_trigger 快照的完整处理规则见【说明补充④】<br><br><br>                                                                                                         |
| `raw_text`             | 长文本                                                         | 视 input_type 而定                                                             | 用户输入的原始文字。安全检测层必须读这个字段，不能读蒸馏后的文字。mood_slider 单独输入时本字段为空，安全检测的处理方式见【说明补充③】；system_trigger 快照本字段为空，见【说明补充④】<br><br><br>                                                                                                                                                                                                    |
| `mood_slider_value`    | 整数（-2~2）                                                   | 仅 input_type=mood_slider 时必填                                               | 对应"低落⇄平静⇄振奋"滑块<br><br><br>                                                                                                                                                                                                                                                                                                                                                                 |
| `distilled_text`       | 长文本                                                         | 系统生成，仅 input_type=freeform_text、raw_text 非空、且未触发安全检测时才生成 | 经 DeepSeek API 情绪蒸馏后的书面化核心表达，用于向量匹配。生成条件与 inferred_tags 保持完全一致的表述。蒸馏输出只能基于原文已有信息进行概括/精简/书面化，不得添加原文中没有的具体归因，也不得做超出原文范围的解释性推断——这条约束和 background_knowledge 的防幻觉规则、favorite_record 推荐语的"不做诊断式陈述"约束是同一条克制原则在不同环节的延伸。断网或 3s 超时降级时直接取 raw_text<br><br><br> |
| `inferred_valence`     | 整数（-1/0/1）                                                 | 系统推断/映射                                                                  | 这次输入体现的情绪极性，取值来源见下方【说明补充①：三条映射与降级规则】<br><br><br>                                                                                                                                                                                                                                                                                                                  |
| `inferred_tags`        | 字符串数组（关联 tag_dict.tag_id）                             | 选填，系统生成                                                                 | 仅当 input_type=freeform_text 且未触发安全检测时，由 DeepSeek 提取当前状态对应的标签（如"挫折""自省"），严格限定在 tag_dict 已有词表范围内，不允许生成新词，也不允许用近义词硬凑。词表接不住时的处理方式见下方【说明补充②：inferred_tags 留空规则】。端侧落地说明：在 SQLite/Room 中以 JSON 字符串存储（配合 StringListTypeConverter），读取后在 Kotlin 内存中处理<br><br><br>                       |
| `current_need`         | 枚举                                                           | 选填                                                                           | 用户此刻真正想要的是什么。取值：comfort（想被安慰）/ reflection（想思考）/ motivation（想振作）/ calm（想平静）/ inspiration（想要灵感）/ companionship（想要陪伴感）/ growth（想要成长）/ expression（想表达自己）。来源：用户主动选择，或由 DeepSeek 情绪蒸馏顺带从自由文字推断（不新增额外的 LLM 调用）。降级时置为 null<br><br><br>                                                              |
| `inference_confidence` | 浮点数（0~1）                                                  | 选填，仅 AI 推断时有意义                                                       | AI 对 inferred_valence / current_need / inferred_tags 这些推断结果的自评置信度，用于避免系统对模糊表达过度解读。用户主动选择时必须记 1.0，不允许留空，避免被下游权重分档逻辑误判为低置信度推断。降级时置为 null 或 0.0f<br><br><br>                                                                                                                                                                  |
| `weather`              | 字符串                                                         | 选填                                                                           | 记录时的天气。该字段目前不参与推荐排序，仅记录供未来扩展使用，不是当前已生效的信号<br><br><br>                                                                                                                                                                                                                                                                                                       |
| `season`               | 字符串                                                         | 选填                                                                           | 记录时的季节。由本地时间自动换算，目前不参与推荐排序，仅记录供未来扩展使用<br><br><br>                                                                                                                                                                                                                                                                                                               |
| `safety_flag`          | 布尔（true/false）                                             | 是                                                                             | 这次输入是否触发了安全检测层<br><br><br>                                                                                                                                                                                                                                                                                                                                                             |
| `safety_flag_reason`   | 字符串（枚举）                                                 | 仅 safety_flag=true 时必填                                                     | 触发原因的粗粒度分类，不存具体判定依据<br><br><br>                                                                                                                                                                                                                                                                                                                                                   |
| `matched_content_id`   | 字符串（UUID，关联 content.id）                                | 选填                                                                           | 这次快照最终匹配并推送的内容。降级至空状态（ExhaustedEmpty）时留空<br><br><br>                                                                                                                                                                                                                                                                                                                       |

### 说明补充①：三条映射与降级规则

1. `mood_slider_value` → `inferred_valence`：-2、-1 记为 -1；0 记为 0；1、2 记为 1。

2. `input_type=keyword` 时 `inferred_valence` 的来源：关键词输入的可选项，必须直接来自 `tag_dict` 情感基调词表的 `tag_name`（不允许用户自由输入任意关键词），用户选中某个词后，valence 直接取该 `tag_dict` 词条自带的 valence 值，不需要额外推断。

3. `input_type=freeform_text` 时 `inferred_valence` 的来源：

   - **未触发安全检测且云端正常**：`inferred_valence` 由 DeepSeek 在情绪蒸馏这一步顺带从原始表达中推断得出（与 `inferred_tags/current_need` 同一次调用产出，不新增调用），并记录对应的 `inference_confidence`。

   - **云端超时（>3s）或网络异常降级**：`inferred_valence` 优先取同 session 内关联的 `mood_slider_value` 映射值；若无滑块输入，调用层显式兜底为 `0`（中性基准分），`current_need` 置为 null，精排公式自动收敛至低置信度权重档（50/15/20/10/5），`need_match` 恒记 0.0f，平滑实现纯本地精排。

   - **触发安全检测**：蒸馏这一步本身不执行（`distilled_text/inferred_tags` 均不生成），`inferred_valence` 统一记为 -1，且仅用于 `emotion_trend` 的长期趋势统计（详见【说明补充⑤】），不参与偏好画像、不参与内容匹配。

### 说明补充②：inferred_tags 留空规则（重点澄清）

规则：情绪蒸馏提取 `inferred_tags` 时，如果 `tag_dict` 情感基调/主题词表里没有能精确覆盖这次表达的词，这一维直接留空，绝不允许用近义词硬凑（比如原本贴切的是"倦怠"，词表没有，不能强行标成"惆怅"）。

为什么留空不等于推荐变不准：`inferred_tags` 只服务于"向量粗筛 → 标签精排"这条链路里的第二层（精排），不影响第一层的向量粗筛——`distilled_text` 经智谱 Embedding 生成的 1024 维向量本身就承载了完整的现代语义信息，粗筛这一步理解的是"这段话整体在说什么"，不依赖标签维度是否打全。留空的真实代价只是精排阶段少一个可用的标签排序信号，退化为主要依赖高维向量相似度排序，而不是"系统找不到相关内容"。反过来，硬凑一个不准的标签，是主动往精排阶段注入噪声，可能把语义上真正更贴切的候选往后排——两害相权，留空明显更轻。

### 说明补充③：mood_slider 单独输入时的安全检测

产品说明书六.2 要求"无论哪种输入形式都先经过安全检测层，检测的是原始输入内容"。但 `input_type=mood_slider` 且未搭配自由文字时，`raw_text` 为空，安全检测层没有文本可扫描。

补充规则：当 `input_type=mood_slider` 且 `raw_text` 为空时，安全检测不依赖文本规则，改为依赖数值层面的保底规则——`mood_slider_value` 取最低档（-2）若在近期（比如同一 session 内，或近 3 次记录内）连续出现，同样应触发安全兜底展示，用"连续极端负面数值"本身作为触发信号，而不必等到用户愿意打字表达。

### 说明补充④：system_trigger 快照的处理规则

`input_type=system_trigger` 的快照（book 由 emotion_trend 触发生成）不代表用户当次主动表达，处理规则如下：

- `safety_flag` 固定记 false，不过安全检测层；

- 不生成 `distilled_text`、`inferred_tags`，`current_need` 留空；

- 不生成对应的 `snapshot_embedding` 记录（不参与后续向量检索）；

- `emotion_trend` 窗口统计（`sample_count`、`positive/negative_count` 等）显式排除 `input_type=system_trigger` 的快照，只统计用户主动输入（`keyword/freeform_text/mood_slider`）；

- 该快照仅用于心迹记录回溯"哪天系统主动推了哪本书"。

### 说明补充⑤：safety_flag=true 快照在 emotion_trend 中的统计规则

- `safety_flag=true` 的快照（`input_type ∈ {keyword, freeform_text, mood_slider}`，不含 `system_trigger`）计入 `emotion_trend.sample_count`，且其 `inferred_valence` 统一按 -1 计入 `negative_count` 的统计。

- 这条规则不影响已有的两条规则：`safety_flag=true` 快照依然不参与偏好画像（`user_profile`）的计算，也依然不参与任何情感基调标签为"孤独""伤感"类内容的匹配计算。

- 三个统计口径的分工清晰：

  1. `emotion_trend.sample_count / negative_count`（服务长期趋势判断）：包含 `safety_flag=true` 快照，排除 `system_trigger` 快照；

  2. `user_profile.total_snapshot_count`（服务冷启动判断）：排除 `safety_flag=true` 快照，排除 `system_trigger` 快照（按 session 计数且以存在有效 `matched_content_id` 判定）；

  3. `user_profile` 各偏好数组 / 内容匹配（服务个性化排序）：排除 `safety_flag=true` 快照涉及的内容匹配环节，`system_trigger` 快照本身不产生匹配行为。

## 二、tag_gap_log（词表缺口记录表，系统派生数据）

留空不是终点，而是把"词表接不住的真实信号"攒下来，作为未来迭代 `tag_dict` 的依据——让词表被真实使用数据驱动着生长，而不是要求一开始就预判所有可能的表达。

| **字段**                         | **类型**                | **必填** | **说明**                                                                 |
| -------------------------------- | ----------------------- | -------- | ------------------------------------------------------------------------ |
| `candidate_word`                 | 字符串                  | 是       | LLM 判断最贴切、但 tag_dict 里没有对应词的那个词（如"倦怠"）<br><br><br> |
| `tag_type_guess`                 | 枚举（情感基调 / 主题） | 是       | 这个候选词大致属于哪个标签类型，方便后续分类查看<br><br><br>             |
| `occurrence_count`               | 整数                    | 是       | 这个词被建议过的次数，同一候选词重复出现时递增，不新建记录<br><br><br>   |
| `first_seen_at` / `last_seen_at` | 时间戳                  | 是       | 首次 / 最近一次出现的时间<br><br><br>                                    |

端侧落地说明：`inferred_tags` 判断某个维度需要留空时，通过 Room DAO 执行 SQL 原子插入与自增 `INSERT INTO tag_gap_log ... ON CONFLICT DO NOTHING`，不阻塞推荐主线程。

## 三、emotion_trend（情绪趋势统计表，系统派生数据）

端侧实现说明：在 SQLite/Room 本地落地时，对应为实体表 `emotion_trend_cache`。每次新增有效快照后，在 Room 事务（`db.withTransaction`）中串行化重新计算并覆写该表单行数据，结合 CAS 乐观锁（`WHERE user_id = :userId AND updated_at <= :nowMs`）防止乱序覆盖，推荐引擎启动时直接读取，避免全表扫描。

| **字段**                            | **类型**                                       | **必填** | **说明**                                                                                                                                                                                                                                                                                                                               |
| ----------------------------------- | ---------------------------------------------- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `window_end_date`                   | 日期（字符串）                                 | 是       | 本次统计窗口的截止日期（由 `DateTimeFormatter.ISO_LOCAL_DATE` 线程安全生成）<br><br><br>                                                                                                                                                                                                                                               |
| `window_days`                       | 整数                                           | 是       | 滑动窗口跨度，固定为偶数（默认 14 天）<br><br><br>                                                                                                                                                                                                                                                                                     |
| `sample_count`                      | 整数                                           | 是       | 窗口内实际参与统计的 snapshot 总数。统计口径：显式排除 input_type=system_trigger 的快照；显式包含 safety_flag=true 的快照。窗口内 snapshot 数低于最小样本量门槛（建议 5 条）时，不论比例多高都不触发 book 推荐，避免小样本误触发<br><br><br>                                                                                           |
| `positive_count` / `negative_count` | 整数                                           | 是       | 绝对计数，配合比例做交叉校验，避免小样本下比例失真。safety_flag=true 快照的 inferred_valence 统一按 -1 计入 negative_count<br><br><br>                                                                                                                                                                                                 |
| `negative_ratio`                    | 浮点数（0~1）                                  | 是       | 窗口内负面记录占比。sample_count = 0 时统一记 0.0，不进行除法计算，避免产生未定义值污染下游判定<br><br><br>                                                                                                                                                                                                                            |
| `positive_ratio`                    | 浮点数（0~1）                                  | 是       | 窗口内正面记录占比。sample_count = 0 时同样统一记 0.0，不进行除法计算<br><br><br>                                                                                                                                                                                                                                                      |
| `emotion_delta`                     | 枚举（improving / stable / declining）         | 是       | 比较最近 7 天与前 7 天的 negative_ratio 变化得出。两个子窗口天数固定为 window_days/2（默认 14/2=7天）。子窗口样本量门槛：若任一 7 天子窗口内样本数低于 3 条（含 0 条），emotion_delta 记为 stable，代表"无充分显著趋势证据"的保守默认输出，不代表对用户真实心理状态做出了确定性平稳的判断<br><br><br>                                  |
| `safety_trigger_count`              | 整数                                           | 是       | 窗口内触发安全检测的次数。本字段必须由系统在统计时通过 `COUNT(snapshot WHERE created_at >= now - window_days AND safety_flag = true)` 动态聚合计算得出，严禁实现为全局持久化的自增累加器。确保历史安全快照滑出 14 天窗口后该值自然归零，允许 trend_status 正常回落至"正常"，从机制上杜绝状态机被永久死锁在"持续偏负面预警"<br><br><br> |
| `trend_status`                      | 枚举（正常 / 持续偏负面预警 / 已触发book推荐） | 是       | 当前趋势状态，避免同一段低落期内重复触发 book 推荐。状态转移完整规则（含回落路径、safety_trigger_count 联动规则与阅读态阻挡保护 isBookBlocking）见 recommendation_engine 六.0 节<br><br><br>                                                                                                                                           |
| `last_book_recommend_at`            | 时间戳                                         | 选填     | 上一次真正成功触发 book 推荐并向用户呈现的时间。若触发逻辑因存在未开始/在读记录、处于 7 天缓冲期或候选池为空而被拦截跳过，不更新本字段<br><br><br>                                                                                                                                                                                     |

触发规则：`negative_ratio` 超过阈值（建议 60%）且 `sample_count` 达到最小样本量门槛（5条）、且 `trend_status` 不是"已触发book推荐"、且距 `last_book_recommend_at` 超过冷却期、且当前没有正在读的书，才触发一次 book 推荐。若 `emotion_delta` 已经是 `improving`，即便 `negative_ratio` 暂时还偏高，也应降低触发倾向或直接跳过。

## 四、life_event（人生事件表）

| **字段**         | **类型**                         | **必填**     | **说明**                                                                                                             |
| ---------------- | -------------------------------- | ------------ | -------------------------------------------------------------------------------------------------------------------- |
| `event_id`       | 字符串（UUID）                   | 是           | 唯一标识<br><br><br>                                                                                                 |
| `content`        | 长文本                           | 是           | 事件描述<br><br><br>                                                                                                 |
| `occurred_at`    | 日期/字符串                      | 选填         | 事件发生的大致时间<br><br><br>                                                                                       |
| `recorded_at`    | 时间戳                           | 是           | 记录时间<br><br><br>                                                                                                 |
| `related_tags`   | 字符串数组（关联 tag_dict）      | 选填         | 关联的主题标签，必须复用已有词表<br><br><br>                                                                         |
| `impact_level`   | 枚举（minor / moderate / major） | 选填，建议填 | 事件的影响程度。例如骨折住院调养应判为 major，喝了杯咖啡判为 minor<br><br><br>                                       |
| `is_active`      | 布尔（true/false）               | 选填，建议填 | 事件是否仍在持续影响心境。比如住院期间 is_active=true；康复后改为 false，系统便不再拿来影响当下推荐<br><br><br>      |
| `emotional_tone` | 整数（-1/0/1）                   | 选填         | 事件本身的情绪基调，口径与 inferred_valence 一致。该字段目前仅用于心迹记录与用户自主回顾，不参与推荐算法<br><br><br> |

不参与时间衰减——人生事件是客观史实，不该随时间"变淡"，但 `is_active` 可以让系统知道"这件事虽然发生过，但现在没那么相关了"。

## 五、favorite_record（收藏记录表）

| **字段**         | **类型**                                             | **必填**       | **说明**                                                                                                                                                                                                                                                                                       |
| ---------------- | ---------------------------------------------------- | -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`             | 长整数（自增主键）                                   | 是             | 唯一标识（端侧主键）<br><br><br>                                                                                                                                                                                                                                                               |
| `content_id`     | 字符串（UUID，关联 content.id）                      | 是             | 被收藏的内容。端侧落地说明：外键声明为 `ForeignKey.NO_ACTION`，严禁物理级联删除，彻底保障用户历史心迹资产不因内容库批量下线而被连带删除<br><br><br>                                                                                                                                            |
| `favorited_at`   | 时间戳                                               | 是             | 收藏时间<br><br><br>                                                                                                                                                                                                                                                                           |
| `snapshot_id`    | 字符串（UUID，关联 user_state_snapshot.snapshot_id） | 选填           | 如果这条收藏是某次推荐匹配的结果，关联回产生它的那次 snapshot，方便回溯"当时是什么心情下收藏的这条内容"<br><br><br>                                                                                                                                                                            |
| `source_context` | 枚举（daily_match / book_recommend / manual_browse） | 选填           | 这条收藏来自哪个场景——日常匹配推的、book 推荐触发的、还是自己浏览内容库手动收藏的<br><br><br>                                                                                                                                                                                                  |
| `recommend_text` | 长文本                                               | 选填，系统生成 | 用户点击收藏的那一刻，系统当次生成的"为什么此刻推给你"说明文案的完整快照，与 content_id 一起写入。只有在用户实际点击收藏的那一刻才生成并写入这个字段，不收藏的推荐不落库。适用场景：daily_match 对应现场拼接文案；book_recommend 对应已录入的 curator_note；manual_browse 通常为空<br><br><br> |

## 六、user_profile（长期偏好画像，系统派生聚合数据）

| **字段**                 | **类型**                           | **说明**                                                                                                                                                                                                                                                                                                 |
| ------------------------ | ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `computed_at`            | 时间戳                             | 最近一次计算时间<br><br><br>                                                                                                                                                                                                                                                                             |
| `preference_window_days` | 整数                               | 计算"当前偏好"只统计最近多少天内的收藏记录，建议默认 60~90 天<br><br><br>                                                                                                                                                                                                                                |
| `genre_preference`       | 数组（tag_id + count）             | 窗口内收藏内容的体裁标签频次统计<br><br><br>                                                                                                                                                                                                                                                             |
| `theme_preference`       | 数组（tag_id + count）             | 窗口内收藏内容的主题标签频次统计<br><br><br>                                                                                                                                                                                                                                                             |
| `style_preference`       | 数组（tag_id + count）             | 窗口内收藏内容的风格标签频次统计<br><br><br>                                                                                                                                                                                                                                                             |
| `format_preference`      | 数组（granularity + count 或比例） | 窗口内收藏内容按颗粒度的分布统计。用途澄清：目前仅用于用户自主回顾个人收藏的颗粒度分布展示，不参与 recommendation_engine 的 preference_boost 计算<br><br><br>                                                                                                                                            |
| `total_snapshot_count`   | 整数                               | 累计快照总数，用于判断冷启动是否结束。统计口径：仅统计 safety_flag=false 且 input_type ∈ {keyword, freeform_text, mood_slider} 的快照。统计单位与判定方式：同一 session 内的多条快照，以该 session 内是否存在 matched_content_id 不为空的快照为准，只计 1 次（排除未真正产生推送的 session）<br><br><br> |
| `cold_start_completed`   | 布尔（true/false）                 | 是否已经跑完冷启动阶段（前 5 次产生有效推送的 session 不做个性化排序）<br><br><br>                                                                                                                                                                                                                       |

端侧实现说明：在 Android/Room 本地实现中，偏好频次由独立的派生计数表 `user_preference_count(tag_type, tag_id, frequency)` 维护。用户点击收藏时通过 SQLite 数据库层原子自增（`ON CONFLICT(tag_type, tag_id) DO UPDATE SET frequency = frequency + 1`）递增对应频次，精排时一次性加载为内存不可变 Map，彻底免除在 5000+ 条内容库的主推荐链路上执行高延迟的三表 JOIN 聚合与 Lost Update 风险。

## 七、content_exposure（内容曝光记录表，系统派生数据）

| **字段**              | **类型**                          | **必填** | **说明**                                                                                                                                                    |
| --------------------- | --------------------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `content_id`          | 字符串（UUID，关联 content.id）   | 是       | 内容<br><br><br>                                                                                                                                            |
| `exposure_type`       | 枚举（instant / extended / deep） | 是       | 按消费时长量级分档，不手动维护，从 content.granularity 派生：instant（seed / fragment / work，3天）；extended（essay，7天）；deep（book，90天）<br><br><br> |
| `last_pushed_at`      | 时间戳                            | 是       | 最近一次被推送的时间<br><br><br>                                                                                                                            |
| `push_count`          | 整数                              | 是       | 累计推送次数<br><br><br>                                                                                                                                    |
| `last_recommend_text` | 长文本                            | 选填     | 最近一次推送时的导读文案<br><br><br>                                                                                                                        |

权威来源说明：`global_wisdom_library` 的 content 主表上也维护了 `last_pushed_at` 等冗余展示字段，曝光冷却判断的权威来源始终是本表（`content_exposure`）。精排阶段由 Repository 包装分批切片查询（`chunked(900)`）一次性加载映射，彻底规避 SQLite 999 变量限制。

## 八、book_progress（书籍阅读进度表）

| **字段**      | **类型**                                          | **必填** | **说明**                                                                                                                   |
| ------------- | ------------------------------------------------- | -------- | -------------------------------------------------------------------------------------------------------------------------- |
| `content_id`  | 字符串（UUID，关联 content.id，granularity=book） | 是       | 对应哪本书<br><br><br>                                                                                                     |
| `book_status` | 枚举（未开始 / 在读 / 读完 / 搁置）               | 是       | 手动维护的极简四态标记。推荐这本书时默认写入"未开始"；开始读了手动改成"在读"；读完了改"读完"；不想读了改"搁置"<br><br><br> |
| `updated_at`  | 时间戳                                            | 系统维护 | 状态最近一次变更的时间<br><br><br>                                                                                         |
| `started_at`  | 时间戳                                            | 选填     | 真正开始阅读的时间<br><br><br>                                                                                             |

联动与拦截规则：

1. 若当前存在 `book_status ∈ {未开始, 在读}` 的记录，或最近一次状态变更（`updated_at`）距今不足 7 天（缓冲期），通道 A 与通道 B 均不触发新的 book 推荐。

2. 被拦截期间，系统不生成新的 `system_trigger` 快照，亦不更新 `last_book_recommend_at` 时间戳。

3. 同一时刻至多存在一条处于阻塞态（未开始/在读）的记录。

4. 若 `book_status=未开始` 持续超过 4 周，前端在书架界面提供非侵入式轻量引导提示（"是否移入书架或标记搁置"），由用户主动操作，系统绝不在后台自动修改状态。

## 九、snapshot_embedding（快照语义向量表，系统派生数据）

| **字段**        | **类型**                                             | **必填** | **说明**                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------- | ---------------------------------------------------- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `snapshot_id`   | 字符串（UUID，关联 user_state_snapshot.snapshot_id） | 是       | 对应哪次快照<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `model_version` | 字符串                                               | 是       | 生成向量所用的模型版本，统一为 **`zhipu-embedding-3-1024`**，必须和 content_embedding 严格一致<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                           |
| `vector`        | 向量（浮点数组 / BLOB）                              | 是       | 具体的 1024 维稠密向量数值。端侧存储说明：采用 BLOB（1024 个 Float 经 ThreadLocal `ByteBuffer` Little-Endian 序列化为 4096 字节的 `ByteArray`）格式存储，并强制进行 L2 归一化（$\Vert\vec{v}\Vert_2 = 1.0$）。生成前提为 safety_flag=false；按 input_type 分源生成：• freeform_text：基于 distilled_text；• keyword：基于 tag_dict 词条语义；• mood_slider：基于三档固定模板短语；• system_trigger、safety_flag=true 或智谱 API 调用异常时均不生成本记录（下游自动触发 fallbackWideCandidates 降级粗筛）<br><br><br> |
| `created_at`    | 时间戳                                               | 系统维护 | 生成时间<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |

## 十、暂不实现的维度（占位说明）

- 人生阶段（抽象分类，如"学生期""康复期"）：具体事件已由 life_event 完整承载，抽象分类缺乏清晰边界，持续暂不实现。

- 精力（energy_level）：缺乏可靠低成本提取方式，current_need 已部分覆盖需求，持续暂不实现。

- 思考方式 / 价值倾向：缺乏可操作判定规则，持续暂不实现。

- 阅读时长 / 是否完整阅读（reading_history）：在短内容+慢节奏场景下信噪比极低，加了大概率是脏数据，持续不实现。

- book 精细阅读进度（百分比/章节）：极简四态已满足防重复推荐需求，精细追踪成本高，列为未来扩展点。

- 纪录片/电影等影视形态：等 book 机制经实际使用验证后再考虑扩展。

- safety_event_log 独立拆表：当前数据量级不需要，保留在 snapshot 中。

- life_event 参与推荐算法：目前仅供自主回顾，不参与 final_score / book_score 计算。

- format_preference 参与推荐排序：目前仅用于个人回顾展示，不参与 preference_boost 计算。

## 十一、关于外部 AI 分析意见的决策记录（终版，共 7 条）

1. 【不采纳】停留时长/滑动速度/重复阅读等行为信号——信噪比天然偏低，大概率产出脏数据，坚决不采纳。

2. 【不采纳】"一次一条"改为"阅读流/策展 journey"——属于产品定位层面的重构，违背极简策展初心，不予采纳。

3. 【暂不采纳】reading_intent（阅读意图）——与 current_need 存在概念重叠，先跑通最小闭环。

4. 【已采纳】tag_dict 候选新标签：独处（情感基调）、日常（主题）——已正式采纳并收录。

5. 【采纳为设计原则，不落库为字段】current_need 在推荐排序中的权重与双重作用——已在推荐引擎实现双档位加权与反向降权。

6. 【不采纳】state_card（临时推理对象）——属于内部实现细节，不作为数据表规范。

7. 【不采纳】life_scene / daily_scene 作为独立用户状态维度——本质是早期否决的"用户人格模型"变体，不采纳。

## 十二、版本沿革小结

| **版本**          | **核心变化**                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| v0.1~v0.12        | 基础字段定型、冷启动 session 口径修正、三条映射规则扩展、安全快照统计分流。<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| v0.13~v0.15       | 补齐 sample_count=0 统一记 0.0；补齐 safety_flag=true 不生成快照向量；明确 safety_trigger_count 动态聚合机制；补充 7 天缓冲期与拦截不更新计时规则。<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                                          |
| v0.16             | 明确 inferred_tags（JSON）、snapshot_embedding（BLOB FloatArray L2归一化）及偏好频次增量表规范；明确 emotion_trend_cache 实体与 $O(1)$ 读缓存。<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                                                              |
| v0.17             | 结合联网混合架构与 5000+ 条扩容演进修订：①一节明确调用 DeepSeek API 执行情绪蒸馏与画像推断；②九节明确采用智谱 `Embedding-3`（1024 维，4096 字节 BLOB）；③全篇关联规范文档版本号升级对齐。<br><br><br>                                                                                                                                                                                                                                                                                                                                                                                    |
| v0.18             | 依据代码级穿透审查全面闭环修订：①一节明确 DeepSeek 3s 超时与协程结构化取消隔离；②一节将 `idx_snap_created_filter` 补齐 `inferred_valence` 升级为真实覆盖索引；③三节明确 `EmotionTrendCalculator` 采用 `DateTimeFormatter` 线程安全格式化与阅读态阻挡保护；④六节明确 `user_preference_count` 采用 SQLite `ON CONFLICT DO UPDATE` 原子自增消除 lost update 风险；⑤全篇关联规范文档版本号升级对齐。<br><br><br>                                                                                                                                                                             |
| **v0.19（本版）** | 依据 AI 审查 1.0 专项审查全面闭环修订：①一节与三节明确快照写入与趋势重算由 Room `db.withTransaction` 事务与 CAS 乐观锁（`updated_at <= :nowMs`）封装，彻底消除并发 Lost Update；②五节明确 `favorite_record` 外键采用 `ForeignKey.NO_ACTION`，禁止物理级联删除保护心迹资产；③一节说明补充①闭环云端降级打分兜底（`safeUserValence ?: 0` 与 `current_need = null`）；④九节明确智谱向量异常时不生成快照向量记录并触发下游宽表降级粗筛；⑤全篇关联规范文档版本号升级对齐（产品说明书 v0.13 / global_wisdom_library v0.16 / recommendation_engine v1.15 / 客户端混合架构与工程落地规范 v1.2）。 |
| ``                |                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
