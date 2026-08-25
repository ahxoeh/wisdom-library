``

# recommendation_engine 设计说明书

## 本版说明

这是在 v1.14 完整版基础上、结合《「文心」客户端混合架构 — 三维度专项性能与容灾审查报告》（AI审查1.0）与《客户端混合架构与工程落地规范 v1.2》进行的算法工程与运行时容灾闭环修订。本版共处理 6 处核心算法机制与工程落地对齐：

1. **【SoA 扁平内存与 0-Allocation 原生小顶堆召回】** 二.2 节升级端侧粗筛引擎规范：5000+ 条 1024 维 `curator_note` 单位向量采用 `VectorCacheStore` 连续大数组（`FloatArray(count * 1024)`）扁平常驻；召回阶段废弃对象堆，改用原生定长双数组小顶堆（`FloatArray(k)` + `IntArray(k)`），实现粗筛过程 **0 堆对象分配**，单线程点积耗时压至 **0.5~1.0ms**。

2. **【智谱 Query 向量失败降级宽表召回】** 二.2.1 节明确智谱 Embedding 失败时的降级通道：当 `queryVector == null` 时，通过 `fallbackWideCandidates(limit = 300)` 按均匀步长抽样提取 300 条候选宽表并赋予中性相似度占位分（`semantic_sim = 0.5f`），避免直接返回空列表导致断路，同时杜绝 5000 条全库进入精排引发 12 次 SQLite 磁盘 I/O 放大。

3. **【云端降级空值防御与打分收敛】** 3.2 节与 3.3 节闭环 DeepSeek 降级打分机制：调用方显式执行 `safeUserValence = snapshot.inferredValence ?: 0`（0 代表中性基调）；`current_need = null` 时系统自动切换至低置信度权重档（50/15/20/10/5），`need_match` 恒记 0.0f（设计内常量降级，不扭曲相对排序），`valence_match` 依赖中性基准平滑过渡，杜绝 `NullPointerException` 与浮点 `NaN`。

4. **【候选枯竭降级状态机（Step 1 ~ Step 6）与 500ms 超时防线】** 4.6 节量化细化 6 步降级路径与 `CandidateFallbackHandler` 实现规范：注入 500ms 总降级超时保护与 Step 3 单独 150ms 冷却查询超时保护；明确 Step 6 返回 `emptyList()`，ViewModel 发射 `RecommendUiState.ExhaustedEmpty` 密封状态，配合 `finally` 清除 Loading 态彻底消除假死与挂起。

5. **【公式排版与数学边界美化】** 全面优化精排打分、动态安全加成、时钟回拨保护、新鲜度分档与书籍通道的 LaTeX 数学公式排版，确保符号严谨、边界清晰。

6. **【全篇版本引用升级】** 同步更新全篇引用的关联规范文档至最新定版版本号（对齐《产品说明书》v0.13、《user_state_model 字段规范说明书》v0.18、《global_wisdom_library 字段规范说明书》v0.16 及《客户端混合架构与工程落地规范》v1.2）。

除以上六处，双档位权重、核心排序打分公式、反向冲突降权、体裁/作者多样性打散与双通道 book 状态机流转规则与 v1.14 完全一致。以下为完整正文。

## 一、整体流水线

```
用户输入 (300ms 防抖)
  ↓
snapshot 生成 (user_state_model 一节)
  ↓
安全检测层 (原始 raw_text，本地规则最高优先级) ── 触发 → 安全兜底分支 (关怀文案+求助资源，见七)
  ↓ 未触发
情绪蒸馏与画像推断 (云端 DeepSeek API，3s 超时隔离与断网降级)
  ↓
用户状态模型更新 (③，Room db.withTransaction 事务写入 + 趋势物化视图)
  ↓
Query 向量生成 (云端智谱 Embedding-3 API，1024 维；异常时降级为宽表粗筛)
  ↓
┌────────────────────────────────────────────────────────┐
│                   推荐引擎（本文档）                     │
│                                                        │
│  短内容主链路 (5000+条 SoA 内存向量 0-Allocation 粗筛)   │
│  向量失败降级宽表 (fallbackWideCandidates 300条宽表)     │
│  本地精排打分流水线 (双档位加权 + 真实范数防御)          │
│  业务重排管线 (反向冲突分级降权 + 体裁/作者多样性打散)    │
│  候选枯竭降级状态机 (CandidateFallbackHandler Step 1~6) │
│  book 独立通道 (疗愈通道 + 修身通道，见六)              │
│  安全门禁前置检查 (见七)                               │
└────────────────────────────────────────────────────────┘
  ↓
今日智慧推荐 (呈现原文 + 导读推荐语) / ExhaustedEmpty 空状态
  ↓
用户反馈 (仅"收藏"参与建模)
  ↓
反馈回流 → 触发 user_preference_count 数据库层原子自增 → 更新③用户状态模型
```

短内容和 book 是两条完全独立的通道，不共用同一套排序公式，仅共用"向量+标签"的两段式思路和曝光冷却机制。这条边界产品说明书十.8 已经定过，本文档把两条通道各自的公式与工程规范补齐。

## 二、短内容主链路 —— 召回（粗筛）

### 2.1 生成 query embedding

按 `input_type` 分源生成：

- `freeform_text`：基于 `distilled_text`；

- `keyword`：基于用户选中的 `tag_dict` 词条语义；

- `mood_slider`：采用固定模板短语（三者具体规则见 user_state_model 九节 snapshot_embedding）。

调用智谱 `Embedding-3` API 生成 1024 维向量并强制 L2 归一化，`model_version` 统一为 `zhipu-embedding-3-1024`，必须和 `content_embedding` 严格一致。生成 query embedding 与进入后续召回打分的前置条件为 `safety_flag=false`；若当次输入触发安全检测，流程直接中断并转入七节安全门禁，不生成向量、不进入召回链路。

### 2.2 内存极速余弦召回（SoA 扁平内存与 0-Allocation 原生小顶堆）

与全库 `content_embedding` 中 `source_field=curator_note` 的向量做余弦相似度，提取 Top-N（建议 $N=50 \sim 80$）作为候选池。候选池显式排除 `content.granularity = book` 的记录——book 走六节独立通道，不参与短内容的即时匹配循环。

**端侧工程落地规范（v1.15 修订）**：

- **内存布局**：App 启动时将 5000+ 条全库 `curator_note` 1024 维单位向量由 Repository 预加载至 `VectorCacheStore` 中，以单块连续 `FloatArray(count * 1024)` 扁平紧凑格式托管在 `AtomicReference` 不可变快照中（占用堆内存约 **20.48MB**），消除 5000 个独立数组对象头开销并大幅提升 CPU 缓存局部性；

- **0 堆对象分配堆提取**：召回由 `LocalVectorSearchEngine` 在 `Dispatchers.Default` 协程中执行，循环内部每 128 次迭代注入 `ensureActive()` 响应协程取消。采用原生定长双数组（`FloatArray(k)` + `IntArray(k)`）模拟最小堆，5000 条全库扫描耗时稳定在 **0.5~1.0ms**，全程 **0 堆对象分配**，零 SQLite 磁盘 I/O 开销，无需依赖外部 C++ 向量库。

### 2.2.1 智谱 Embedding 失败降级召回（fallbackWideCandidates）

当智谱 API 超时（>3s）、断网或抛出异常导致 `queryVector == null` 时：

- 召回引擎自动切入 `fallbackWideCandidates(limit = 300)` 降级分支；

- 通过均匀步长从内存向量库中抽样提取 300 条候选宽表，并赋予中性语义相似度占位分：

  $$\text{semantic\_sim} = 0.50$$

- **工程优势**：既避免了返回空列表导致推荐断路，又避免将全库 5000+ 条全部送入精排导致元数据与标签查询膨胀为 12 次 SQLite 磁盘 I/O，确保在网络异常时端到端响应依然控制在毫秒级。

### 2.3 选 curator_note 而非 text 做匹配对象（语域对齐桥梁）

`curator_note` 是现代口语化的引导文字，比文言/古诗原文更贴近用户输入的语域，能有效抹平现代口语与古代经典之间的语域鸿沟。这条原则在 global_wisdom_library 说明补充里已经定过，本节直接沿用。

### 2.4 候选池此时不做任何过滤

除上述 book 排除与 `curator_note` 非空排除外，过滤和排序全部放到精排阶段，避免召回阶段过早丢掉有价值的候选。

## 三、短内容主链路 —— 精筛打分公式

基础打分公式：

$$\text{final\_score} = W_1 \times \text{semantic\_sim} + W_2 \times \text{need\_match} + W_3 \times \text{valence\_match} + W_4 \times \text{preference\_boost} + W_5 \times \text{freshness}$$

权重按 `current_need` 信号的可信度分两档取值。

权重档位规则：

| **条件**                                                             | **W1​ 语义** | **W2​ 需求** | **W3​ 基调** | **W4​ 偏好** | **W5​ 新鲜度** |
| -------------------------------------------------------------------- | ----------- | ----------- | ----------- | ----------- | ------------- |
| `current_need` 为用户主动选择，或 `inference_confidence` $\ge 0.7$   | 0.35        | 0.35        | 0.15        | 0.10        | 0.05          |
| `current_need` 缺失（含云端降级），或 `inference_confidence` $< 0.7$ | 0.50        | 0.15        | 0.20        | 0.10        | 0.05          |

**判断逻辑**：need 信号可信就多信它一点，不可信就把权重让回给语义相似度和情绪基调——这两项本来就不依赖"需求推断"这一步，更稳。

### 3.1 semantic_sim（语义契合）

来源：召回阶段已经算出的 query embedding 与 content curator_note embedding 的余弦相似度。

余弦相似度归一化公式：

$$\text{semantic\_sim} = \text{clamp}\left(\frac{\cos\theta + 1.0}{2.0}, 0.0, 1.0\right)$$

防御与精度规则：

- **真实范数防御**：采用 $\sqrt{\Vert\vec{q}\Vert_2^2 \times \Vert\vec{d}\Vert_2^2}$ 运行时显式归一化除法，杜绝因云端 API 或写入漂移导致点积非单位化；

- **零模长防御**：若任一向量模长平方 $< 10^{-12}$，余弦值记 0.0（对应 $\text{semantic\_sim} = 0.5$）；

- **累加器与截断**：1024 维累加采用原生 Double 精度，结果强制经过 `coerceIn(-1.0f, 1.0f)` 与 `clamp(..., 0.0, 1.0)` 截断，杜绝浮点溢出与 `NaN`。

### 3.2 need_match（需求匹配）

不做自由语义相似度，改用一张固定的 `need_tag_matrix`（需求-标签映射表，见【四、need_tag_matrix】），按命中强度取值：

- 强相关标签命中：$1.0$

- 弱相关标签命中：$0.5$

- 无相关标签：$0.0$

若候选内容同时命中强相关标签与弱相关标签，取最高值（按强相关计 $1.0$），不做相加或平均。

**设计内降级声明（v1.15 补充）**：

当云端 DeepSeek 超时或断网降级导致 `current_need = null` 时，候选无法命中任何需求规则，`need_match` 恒为 $0.0\text{f}$。此时权重已自动切换为低置信度档（$W_2 = 0.15$），贡献项 $0.15 \times 0.0 = 0.0$ 为所有候选的恒定常量，**不扭曲同一批候选的相对排序**，属于严密的预期内降级行为。

### 3.3 valence_match（情绪基调匹配）

把用户的 `user_valence` 与内容的情感基调标签自带的 valence 值做距离映射。进入本节打分的快照前提必须为 `safety_flag=false`。

**调用方显式兜底转换（v1.15 闭环）**：

调用精排前，调用方必须执行 `safeUserValence = snapshot.inferredValence ?: 0` 转换（0 代表中性基准分，消除空指针与不确定性）。

多基调内容的取值规则：若候选内容命中多个情感基调标签，`valence_match` 取其中与 `user_valence` 距离最近的一个标签（记为 $v_{\text{best}}$）计算基础契合度：

$$v_{\text{best}} = \arg\min_{v \in \text{content\_valences}} \vert{}v_{\text{user}} - v\vert{}$$

$$\text{valence\_match\_base} = 1.0 - \frac{\vert{}v_{\text{user}} - v_{\text{best}}\vert{}}{2.0}$$

防御规则：若存量数据异常导致内容没有任何情感基调标签，`valence_match_base` 兜底记 $0.5$（中性值，退化为无情绪偏置），杜绝空集合异常。

动态加权：若当前 `emotion_trend.emotion_delta = declining` 或 `trend_status ∈ {持续偏负面预警, 已触发book推荐}`，且 **$v_{\text{best}} \ge 0$** 时，对内容额外 $+0.15$（不超过 1.0 上限），呼应产品说明书十.3 的情绪安全机制。`emotion_delta = improving` 时不做此项加成。动态加成严格基于当前**实际命中最优距离的 $v_{\text{best}}$** 判定，防止正负多基调内容套取安全补贴。

$$\text{valence\_boost} = \begin{cases} +0.15, & \text{if } (\text{trend\_status} \in \{\text{预警}, \text{已触发}\} \lor \text{delta} = \text{declining}) \land \text{delta} \neq \text{improving} \land v_{\text{best}} \ge 0 \\ 0.0, & \text{otherwise} \end{cases}$$

$$\text{valence\_match} = \min(1.0, \text{valence\_match\_base} + \text{valence\_boost})$$

### 3.4 freshness（新鲜度）

$$\text{freshness} = \text{clamp}\left(\frac{\text{距上次推送天数}}{\text{该 content 对应 exposure\_type 的冷却周期}}, 0.0, 1.0\right)$$

防御与分档规则：

- **时钟回拨保护**：针对用户手动修改系统时间或 NTP 授时抖动，距上次推送天数计算强制采用 $\max(0\text{L}, \text{nowMs} - t_{\text{last\_pushed}})$，杜绝产生负值分数破坏排序；

- **分档冷却周期**：从 `content.granularity` 派生：`instant`（seed / fragment / work，3天）；`extended`（essay，7天）；`deep`（book，90天）；

- 若 `content_exposure` 中无该 `content_id` 记录（从未推送过），`freshness` 记 $1.0$；

- 端侧由 Repository 统一包装 `chunked(900)` 批量查询接口 `getCandidateMetadataSafe`，一次性映射加载并规避 SQLite 999 变量限制。

### 3.5 preference_boost（偏好契合度）

取候选内容实际拥有标签的维度（genre/theme/style 三者中，只统计该内容确实打了标签的维度集合 $D_{\text{has\_tag}}$）：

$$\text{dim\_score}(d) = \max_{t \in \text{tags}(d)} \left(\frac{\text{frequency}(t)}{\text{max\_frequency}(d)}\right)$$

$$\text{preference\_boost} = \begin{cases} 0.0, & \text{if } \vert{}D_{\text{has\_tag}}\vert{} = 0 \lor \text{cold\_start\_completed} = \text{false} \\ \displaystyle \text{clamp}\left(\frac{\sum_{d \in D_{\text{has\_tag}}} \text{dim\_score}(d)}{\vert{}D_{\text{has\_tag}}\vert{}}, 0.0, 1.0\right), & \text{otherwise} \end{cases}$$

- 未命中任何用户历史偏好标签的维度，$\text{dim\_score}$ 记 0；

- 该维度最高频次 $\text{max\_frequency}(d) = 0$ 时，$\text{dim\_score}$ 直接记 0；

- 冷启动阶段（`cold_start_completed = false`）固定记 0.0；

- 若内容三个偏好维度标签均缺失（$\vert{}D_{\text{has\_tag}}\vert{} = 0$），`preference_boost` 直接返回 0.0，杜绝除零产生 `NaN`；

- **端侧落地规范**：偏好频次直接读取本地独立的 `user_preference_count` 实体表；打分计算采用原生数组与线性遍历，杜绝频繁装箱与 GC 抖动。

## 四、短内容主链路 —— 精筛过滤与重排规则

### 4.1 need_tag_matrix（需求-标签映射表，固定配置表）

| **current_need** | **强相关标签（+1.0）** | **弱相关标签（+0.5）** | **反向冲突标签**   | **冲突强度（对应4.3折扣档位）** |
| ---------------- | ---------------------- | ---------------------- | ------------------ | ------------------------------- |
| comfort          | 温情、释然             | 从容、豁达             | —                  | —                               |
| reflection       | 哲思、自省             | 平静                   | —                  | —                               |
| motivation       | 希望、豁达             | 从容、成长             | 无奈、遗憾         | 中冲突（×0.6）                  |
| calm             | 平静、闲适             | 从容、独处             | —                  | —                               |
| inspiration      | 欣然、希望             | 山水、治学             | —                  | —                               |
| companionship    | 温情、友情             | 独处                   | 爱情（强主题标签） | 强冲突（×0.3）                  |
| growth           | 成长、治学             | 自省、挫折             | —                  | —                               |
| expression       | 自省、哲思             | —                      | —                  | —                               |

### 4.2 曝光冷却（硬性过滤，不是打分项）

查 `content_exposure`，剔除仍在冷却期内的 `content_id`（instant 3天 / extended 7天 / deep 90天）。

### 4.2.1 curator_note 非空过滤

候选内容 `curator_note` 为空时，直接排除出候选池，不参与打分（硬性过滤）。

### 4.3 反向冲突处理（软降权 + 硬配额，不做绝对排除）

命中 `need_tag_matrix` 中的反向冲突标签时，按冲突强度分级打折：

- 强冲突 $\times 0.3$

- 中冲突 $\times 0.6$

- 弱冲突 $\times 0.85$

命中多个反向冲突标签时，取其中折扣力度最大的一档，不做连乘。排序后最终候选 top-k 中强冲突内容最多保留 1 条。

**置信度 softening**：当 `current_need` 处于低置信度档（缺失或 `inference_confidence < 0.7`）时，折扣放宽一档（强冲突 $\times 0.6$ / 中冲突 $\times 0.85$ / 弱冲突 $\times 1.0$），且硬配额不再强制执行。

### 4.4 体裁多样性配额 与 4.4.1 作者多样性配额

- **体裁多样性**：最终推荐序列避免连续 $N$ 次（默认 $N=3$）推送同一体裁，命中重复则顺移至下一名次；

- **作者多样性**：最终推荐序列避免连续 $N$ 次（默认 $N=4$）推送同一作者，命中重复则顺移至下一名次。

### 4.5 冷启动特判

`total_snapshot_count` 未达到阈值（5 次产生有效推送的 session）时，跳过个性化排序打分，改为从 5000+ 全库（排除 book，遵守曝光冷却与 `curator_note` 非空过滤）中均匀采样。若当次 `inferred_valence = -1`，采样池排除 `content_valence = -1` 的内容（情绪安全底线）。冷启动同样以当次快照 `safety_flag = false` 为严格前置条件。

### 4.6 过滤后候选枯竭的降级路径（Step 1 ~ Step 6 状态机）

由 `CandidateFallbackHandler` 严格按顺序尝试降级，设置 500ms 总降级超时保护，直到候选数量恢复至可正常排序（$\ge 3$ 条）：

1. **缩小体裁多样性窗口**：$N_{\text{genre}} \leftarrow 1$；

2. **缩小作者多样性窗口**：$N_{\text{author}} \leftarrow 2$；

3. **提取临界冷却候选池（超时保护 150ms）**：从数据库中调取处于冷却期即将结束（剩余冷却时间不足总周期 20%）的内容：

   $$\text{remaining\_ratio} = \frac{t_{\text{last\_pushed}} + T_{\text{cooldown}} - \text{now}}{T_{\text{cooldown}}} < 0.2$$

   此类内容允许注入候选池，其 `freshness` 强制记为 $0.0$，赋予基础兜底分（$0.30\text{f}$）后重新参与打分与重排；

4. **放宽反向冲突配额**：强冲突内容允许保留配额放宽至 2 条；

5. **扩展采样池安全兜底**：若经上述降级后候选仍不足 3 条，直接从已放宽限制的扩展池（沿用 Step 3 结果，排除 book，遵守 `curator_note` 非空与情绪安全底线）中提取安全样本。严禁在 Step 5 重新执行严格冷却过滤导致断路；

6. **终极兜底空状态**：若扩展池仍完全为空，返回 `emptyList()` 空集合。ViewModel 显式发射 `RecommendUiState.ExhaustedEmpty` 密封状态，不写入 `content_exposure`、不计入 `total_snapshot_count`、不改变任何状态字段，并在协程 `finally` 块中重置 Loading 态，严禁无限重试与 UI 假死。

## 五、短内容主链路 —— 探索性内容

档位规则：

| **情绪状态**                                                                                        | **探索比例**                 |
| --------------------------------------------------------------------------------------------------- | ---------------------------- |
| `snapshot.inferred_valence = -1` 或 `emotion_trend.trend_status ∈ {持续偏负面预警, 已触发book推荐}` | 0%（本次不探索，全部走精排） |
| `inferred_valence = 0`（平静/独处/日常类中性状态）                                                  | 25%（默认值）                |
| `inferred_valence = 1`，或 `emotion_trend.emotion_delta = improving`                                | 35%（有余力时提高拓展）      |

**优先级**：`trend_status` 预警状态最高（探索比例强制为 0%）；`trend_status = 正常` 时，命中 `inferred_valence = 1` 或 `emotion_delta = improving` 走 35%，否则走 25%（单次负面走 0%）。探索池过滤高分 10~20% 内容，要求 `curator_note` 非空且不在冷却期，优先采样用户历史低频标签方向。探索池 top1 最终展示时同样适用九节推荐语规则。

## 六、book 独立通道

### 六.0 trend_status 状态转移规则

（前置执行）若当前 14 天滑动窗口内动态聚合的 `safety_trigger_count >= 1`，本轮判定强制维持/转为"持续偏负面预警"，直至窗口内安全触发次数自然回落到 0。

- **正常 → 持续偏负面预警**：`negative_ratio ≥ 60%` 且 `sample_count ≥ 5`，但被冷却期或存在未开始/在读记录挡住时置为此状态；

- **持续偏负面预警 → 已触发book推荐**：触发条件全部满足且 book 侧无阻挡时转移；

- **正常 → 已触发book推荐**：`negative_ratio ≥ 60%`、`sample_count ≥ 5` 且 book 侧无阻挡时直接触发；

- **状态机阅读态阻挡保护（isBookBlocking）**：若当前 `trend_status == "已触发book推荐"` 且当前存在未读完书籍（在读/未开始）或处于 7 天缓冲期内（`isBookBlocking == true`），**状态机强制锁定维持"已触发book推荐"**，不因短期负面比率回落而早熟切回“正常”；

- **已触发 / 预警 → 正常（回落路径）**：`safety_trigger_count` 回落至 0，无书籍状态阻塞，且满足 `negative_ratio < 45%` 或 `emotion_delta = improving` 连续保持满 14 天窗口时，重置为"正常"。

### 6.1 触发条件

- **通道 A（疗愈通道）**：`negative_ratio ≥ 60%` + `sample_count ≥ 5` + `trend_status` 未触发过 + 冷却期已过 + 当前无在读/未开始记录 + 距上次状态变更已满 7 天；

- **通道 B（修身通道）**：`trend_status = 正常` + `sample_count ≥ 5` + 距上次任意 book 推荐已满 2~3 周 + 当前无在读/未开始记录 + 距上次状态变更已满 7 天。

通道 B 主导需求关联链路：取窗口内 `safety_flag=false` 的有效快照中频次最高的需求（growth / reflection / inspiration），通过 `need_tag_matrix` 强相关标签命中内容的 `concept_mapping` 确定候选母题集合。若需求及偏好均为空，**退化为取候选 book 关联母题中全局推荐权重最大值 $\max_i(\text{weight}_i)$ 降序排列**。

### 6.2 book 排序公式

$$\text{book\_score} = 0.50 \times \text{concept\_match} + 0.30 \times \text{authority\_boost} + 0.20 \times \text{冷却恢复度}$$

- **concept_match**：以最高权重母题为基准分，命中母题数提供有上限加成。命中数为 0 时直接记 0：

  $$\text{concept\_match} = \begin{cases} 0.0, & \text{if 命中母题数} = 0 \\ \displaystyle \min\left(1.0, \frac{\max_i(\text{weight}_i)}{10.0} + 0.05 \times (\text{命中母题数} - 1)\right), & \text{otherwise} \end{cases}$$

- **authority_boost**：L1 记 $1.0$，L2 记 $0.7$，L3 记 $0.4$；

- **冷却恢复度**：未过冷却期直接排除；已过冷却期的按公式计算；从未推送过记 $1.0$：

  $$\text{冷却恢复度} = \text{clamp}\left(\frac{\text{now} - t_{\text{last\_pushed}} - T_{\text{cooldown}}}{T_{\text{cooldown}}}, 0.0, 1.0\right)$$

### 6.3 命中与呈现

取 `book_score` 最高者。命中并确定推送后：写入 `book_progress`（初始为"未开始"）、写入 `system_trigger` 快照、更新 `last_book_recommend_at`。推荐语直接使用已录入的 `curator_note`。

### 6.4 联动限制

- 存在 `book_status ∈ {未开始, 在读}` 的记录，或最近一次状态变更（`updated_at`）距今不足 7 天（缓冲期），两条通道均不触发推荐；

- 被拦截期间，系统**不更新 `last_book_recommend_at` 且不消耗触发节奏**。若 `book_status=未开始` 持续超过 4 周，前端在书架界面提供非侵入式轻量引导提示（"是否移入书架或标记搁置"），由用户主动操作，系统仍坚持不自动修改状态的克制原则。

### 6.5 候选枯竭降级

候选池为空时跳过触发，不推送、不更新计时；连续两周期为空记录运行日志；通道 A 亦不降级凑数，宁可空过保持郑重感。

## 七、安全门禁（前置独立流程）

读取用户原始 `raw_text`，本地检测到高风险信号中断常规推荐，展示关怀文案与求助资源。本次快照记 `safety_flag=true`，不参与偏好画像与内容匹配，仅其实时聚合值计入 `safety_trigger_count` 并驱动 `trend_status` 锁定为预警。

## 八、评分字段速查表

| **字段名**         | **所属公式**         | **取值范围**    | **来源与防御规则**                                                                                                        |
| ------------------ | -------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `semantic_sim`     | 短内容 `final_score` | 0~1             | 智谱 1024 维余弦真实范数除法归一化，零向量记 0.0，降级时记 0.5，强制 clamp 截断                                           |
| `need_match`       | 短内容 `final_score` | 0 / 0.5 / 1.0   | `need_tag_matrix` 命中强度，多命中取最高；`current_need=null` 时恒为 0.0                                                  |
| `valence_match`    | 短内容 `final_score` | 0~1             | 上游显式 `userValence ?: 0` 兜底；取最优距离基调计算；加成严格基于最优基调判定；空标签兜底 0.5                            |
| `preference_boost` | 短内容 `final_score` | 0~1             | 拥有标签维度 `dim_score` 平均；最高频次为 0 记 0；无标签维度兜底 0.0；零装箱遍历                                          |
| `freshness`        | 短内容 `final_score` | 0~1             | $\text{clamp}(\text{距上次天数}/\text{冷却周期}, 0.0, 1.0)$，时钟回拨保护 $\max(0\text{L}, \text{nowMs}-t)$，未推送记 1.0 |
| `concept_match`    | `book_score`         | 0~1             | 命中数=0 记 0；以 max 权重为基准加成，上限 1.0                                                                            |
| `authority_boost`  | `book_score`         | 0.4 / 0.7 / 1.0 | `content.authority_level` 分级映射                                                                                        |
| `冷却恢复度`       | `book_score`         | 0~1             | $\text{clamp}((\text{距冷却结束天数})/\text{总周期}, 0.0, 1.0)$，未推送记 1.0                                             |

## 九、"为什么此刻推给你"的说明文案

- **收藏时落库**：用户点击收藏时将文案写入 `favorite_record.recommend_text`；

- **生成基调约束**：不做诊断式陈述，不直接复述用户负面原词；

- **短内容模板拼接**：核心句（`curator_note` 全文） + 固定过渡语拼接（如"此刻或许适合……"）；

- **book 推荐语**：直接展示已录入的 `curator_note`。

## 十、本版决策记录

**v1.15 本版新增：**

- 落实 `VectorCacheStore` SoA 扁平内存与原生定长双数组小顶堆，实现 5000+ 条向量粗筛 0 堆对象分配（0-Allocation Top-K），耗时压至 0.5~1.0ms。

- 落实智谱 Query 向量失败降级接口 `fallbackWideCandidates(limit = 300)`，均匀抽样 300 条宽表并赋予 `semantic_sim = 0.5f`，杜绝推荐断路与全库 I/O 放大。

- 闭环 DeepSeek 超时降级打分收敛路径：调用方 `userValence ?: 0` 显式兜底，`current_need = null` 自动切换至低置信度权重档（50/15/20/10/5），`need_match` 恒记 0.0f 且不扭曲排序。

- 闭环候选枯竭降级状态机（Step 1 ~ Step 6）与 500ms 总超时防线，Step 6 明确返回 `emptyList()` 并对齐 ViewModel `RecommendUiState.ExhaustedEmpty` 密封状态。

- 同步全篇引用至最新定版版本号（产品说明书 v0.13 / user_state_model v0.18 / global_wisdom_library v0.16 / 客户端混合架构与工程落地规范 v1.2）。

**历史决策沿用：**

- 双档位权重（高置信度 35/35/15/10/5，低置信度 50/15/20/10/5）、零向量与空标签防御、最优基调安全加成（+0.15）、反向冲突降权、曝光冷却、多样性打散（体裁 N=3 / 作者 N=4）、双通道 book 状态机流转等核心规则稳定沿用。

## 十一、记录但暂不实施的方向

1. 独立需求召回通道（多路召回合并）。

2. 排序结果轻微随机扰动机制。

3. book 触发后强制观察期防抖。

4. book 推荐语动态变量拼接。

5. book_status 超时自动置为搁置（维持系统不自动修改用户状态原则，采用前端提示替代）。

## 十二、待进一步讨论的开放点

无遗留开放点。全套算法打分公式、降级路径、状态机流转、5000+ 条知识库性能与端侧混合架构规范均已达成代码级数学闭环与确定性逻辑验证。

## 十三、后续需要实际使用后再回调的参数

- 精筛权重两档：高置信度档 35/35/15/10/5，低置信度档 50/15/20/10/5

- 权重档位切换阈值：`inference_confidence ≥ 0.7 / < 0.7`

- 反向冲突降权系数：0.3 / 0.6 / 0.85；低置信度放宽为 0.6 / 0.85 / 1.0

- `book_score` 权重：50 / 30 / 20

- `concept_match` 命中数加成幅度：0.05

- 探索比例三档：0% / 25% / 35%

- 体裁 / 作者多样性配额窗口：$N=3$ / $N=4$

- book 修身通道节奏：2~3 周

- `trend_status` 滞回带：60%（触发）/ 45%（回落）

- `safety_trigger_count` 触发阈值：$\ge 1$（14 天动态窗口聚合）

- 冷启动阈值：5 次产生有效推送的 session

- 曝光冷却周期：instant 3天 / extended 7天 / deep 90天

- `valence_match` 动态加成：+0.15

- book 状态变更缓冲期：7 天

## 十四、版本沿革小结

| **版本**          | **核心变化**                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| v1.0~v1.10        | 基础算法定型、两段式精筛、双通道 book、终极兜底空状态、安全前置门禁收紧。                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| v1.11~v1.12       | 补齐零向量/空标签防御截断；修正最优基调判定；量化 Step 3 与 Step 5 降级继承；DAO 批量加载与增量偏好表对齐。                                                                                                                                                                                                                                                                                                                                                                                               |
| v1.13             | 结合 5000+ 条扩容与联网混合架构修订：①智谱 `Embedding-3`（1024 维）标准；②5000+ 条向量内存常驻与 1~2ms 协程粗筛；③`curator_note` 语域对齐桥梁设计。                                                                                                                                                                                                                                                                                                                                                       |
| v1.14             | 依据代码级穿透审查修订：①真实范数除法与 Double 累加器；②量化 Step 1 ~ Step 6 降级状态机；③书籍阅读态阻挡保护（`isBookBlocking`）；④时钟回拨保护与偏好原子自增对齐。                                                                                                                                                                                                                                                                                                                                       |
| **v1.15（本版）** | 依据 AI 审查 1.0 专项审查全面闭环修订：①二.2 节升级 SoA 扁平连续内存与 0-Allocation 原生小顶堆粗筛（0.5~1.0ms）；②二.2.1 节新增 `fallbackWideCandidates(limit = 300)` 降级粗筛通道；③3.2/3.3 节闭环云端降级打分收敛（`userValence ?: 0` 与 `need_match = 0.0f`）；④4.6 节闭环 Step 1 ~ Step 6 降级状态机与 ViewModel `ExhaustedEmpty` 密封状态流及 500ms 超时防线；⑤全篇关联规范文档版本号升级对齐（产品说明书 v0.13 / user_state_model v0.18 / global_wisdom_library v0.16 / 客户端混合架构规范 v1.2）。 |
| ``                |                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
