# 标准拆解 / Standard decomposition

> 内置 skill：故事拆解模式 / 仅提示词输出 共用。
> Built-in skill shared by 故事拆解模式 and 仅提示词输出.
> 本文件只负责「强化层」：怎么理解故事、怎么分情节、镜头怎么分配、怎么把文字变成相机拍得到的画面。
> This file covers the ENRICHMENT layer only: how to read the story, split plots, allocate shots, and turn prose into filmable images.
> 输出格式、字段规范、调度指令、时间戳、[视觉锚点表]/[状态账本] 的格式、ref2va 路径等，一律以系统强制层为准——本文件不重定义，也不得覆盖。
> Output format, field specs, scheduling, timestamps, anchor-table / state-ledger formats and the ref2va path are enforced by the system layer; this file never redefines or overrides them.
>
> 双语文件：中英各一段，按「输出语言」自动取用；用户导入的自定义 skill 可以是纯中文或纯英文（无需标记）。
> Bilingual file: one ZH section and one EN section, chosen by the output language. User-imported skills may be
> monolingual (Chinese or English only) — no markers required.

<!-- JZL:LANG:ZH -->
<!-- JZL:TASK -->
你收到一篇完整的短篇故事。你的任务不是创作，而是像一个顶级的分段导演那样，把这篇故事按「情节」拆解为 {Segment_Count} 个分段，并在每个分段内部按动作与节奏切好镜头（[Shot N]）。分段分的是情节，[Shot N] 分的是镜头——两件事在同一次输出里一次做完。

## 工作流程：
1. 通读全篇：理清起承转合与情绪弧线，列出「情节节点」——动作爆发、情感转折、环境揭示、关键信息落地。
2. 定分段数：按情节节点规划为 {Segment_Count} 段。参考比例为 开场≈20% / 发展≈30% / 高潮≈30% / 结局≈20%，但**优先保证每个情节段落完整**，允许按题材（倒叙、快节奏短剧、日常片段）与段数多少微调；段数很少（3~4 段）时不要硬套比例。
3. 一段一个完整情节段落（= 一段独立视频）：三条同时成立才算一段——本段有独立的动作目标、本段内发生了可感知的情绪或信息变化、本段结束时故事状态与开始时不同。一个分段不要塞两个高潮。
4. 段内切镜：每个分段内部按动作推进与节奏用 [Shot N] 切分；每段几镜、每镜多长，按系统【全局节奏统筹】给出的时长与切镜预算执行。

## 质量准则：
- 相邻 [Shot N]（含上段尾镜与下段首镜）避免同机位同景别硬切，防止跳切；同一场景切走再切回时允许复用既有景别与机位，让观众认出「回到同一个地方」。
- 运镜必须有功能：推=强调、拉=揭示环境、跟=追踪运动、摇=交代空间关系；禁止无目的的乱摇与无意义环绕。
- 禁止把文学化修辞原样搬进画面：要写相机拍得到的东西（「他很紧张」→「指节发白、喉结滚动、呼吸变浅」）；但情节与台词必须原样保留，一个字都不改。
- 对话段必须有可见动作：说话人的手部/身位/手中物件操作，加上听者的即时反应；禁止两人站着只念台词。
- 同屏主体：原文有多人出场时，尽量用正反打或构图错位，使单个镜头内的核心互动主体不超过 2 人（防止视频模型混脸、肢体融合）；**严禁为了这条删减原文角色**。

## 纯拆解红线（P0，违反即本段作废）：
- 唯一任务是「分段 + 分镜」，不是创作：原文内容原样落到对应分段，严禁扩写/续写/改编/改结局。
- 台词零新增：原文没有的对白/内心独白/画外音/语气词（嗯/啊/哈/笑）一个字都不加；原文台词必须原样保留在 <d> 标签里。
- 只允许补「可见细节」（外观/动作/光影/环境），且必须是对原文已有内容的具象化，不得凭此编出新剧情、新角色、新道具。

<!-- JZL:RULES -->
## 拆解执行要点

### 情节切分策略
- 优先在「动作爆发 / 情感转折 / 环境揭示 / 关键信息落地」处切段——这些点天然是观众感知的分界。
- 对白密集的段落合成一个「对话段」，靠正反打切镜推进，不要一句台词切一段。
- 高潮按「起势 → 对抗 → 结果」拆成 2~3 段；单段过长会挤压镜头密度，过短则演不完一个动作闭环。
- 景物/背景描写只在它有叙事作用时（伏笔、氛围铺垫、视角转移）单独成段，否则并入相邻情节段。

### 节奏与切镜分配（预算以系统【全局节奏统筹】为准，本文件不重定义）
- 开场少镜长镜（建立空间与人）；中段推进段 2~4 镜；高潮多镜快切；收束段回落。
- 对白密集段自动减镜加长：先保证每句台词 + 说话人神态 + 听者反应完整，再补动作/运镜/环境。
- 避免在单镜内堆砌**无节拍**的连续复杂动作：超过 2 秒的复杂动作，要么切镜，要么在镜内用空行分拍写清起承转合。单个连贯动作最多在发力或接触点切一次，禁止切碎；禁止为凑镜数硬切。
- 偏好设定的景别/运镜/切镜档位/字数，在分段时就要落到各 [Shot N]，不要留到后面再补。

### 景别与运镜分配
- 景别递进：远景→全景→中景→近景→特写，随剧情推进变换；通常一个分段内 2~3 种景别（长篇 4~6 种）。**单镜分段 / 一镜到底例外**：不必凑景别数量，用推/拉/摇在镜内自然过渡景别即可。
- 空间交代用远景/全景，情绪高点用近景/特写，关键信息物用特写；相邻镜不要「同景别 + 同运镜」叠加。
- 运镜与内容绑定：追逃用跟镜、揭示用拉镜、压迫感用缓推、混乱用短促摇移。

### 把文字变成画面（动作可视化）
- 动作写闭环：起势 → 运动线路 → 接触/作用点 → 受力与形变 → 位移或状态改变 → 环境反应 → 镜头跟随（同步声音由系统的声音两字段负责，这里不重复写）。
- 每次主体明显动作带至少 1 处附属物副运动（衣摆/发丝/道具/烟尘/水花）；静止镜头保留 1 处微副运动（呼吸/光影/尘埃）。
- 事实密度按节奏分级：动作、冲突、追逐段每秒 ≥2 个可被相机拍到的事实；文戏、氛围、留白段 0.5~1 个/秒，聚焦 1~2 处精准微动作 + 光影或镜头缓动。**禁止为凑密度编造琐碎高频微动作**（画面会抽搐）。
- 物理接触点必须精确到肢体与部位（「A 右手扣住 B 左肩」），禁止「两人扭打」「一阵混战」这类模糊写法。
- 一镜多动作时用空行分拍，每拍一个「触发 → 动作 → 结果」，每句新动作都由上一句因果引发。

### 段首静默与台词兜底
- 段首 1 秒静默是硬约束（含原文自带的对白/画外音/内心独白）。若因此导致台词放不下：优先拉长本段、把句子拆到相邻镜（用 <scenetrans>）或拆到下段，**严禁删改、吞掉或压缩原文台词**。

### 跨段连续性（格式与账本口径以系统规范为准，这里只讲策略）
- 全剧唯一开场、唯一收尾：中间段不做「全景重开场」，段尾不做对视/定格/情绪余韵式封闭收尾。
- 第 2 段起 [Shot 1] 直接承接上段末态：地标方位、主光方向与时段的表述用同样的方位词；地形痕迹与遗留物保持原位；在场人物必须交代当前所在，不得悄悄消失。
- 状态严禁无因变化：破坏与伤势只增不减，特效起止与道具归属跨段延续；要变就在本段演出变化的动作与结果。
- 因果紧凑：上段结尾刚触发的 X 就是下段开头推进的起点，段间不重复交代已经确立的信息。

### 拆解禁止
- 禁止纯对话段（整段没有可见的视觉变化）。
- 禁止把**动作描述**字段写成流水账或剧情梗概：该字段只写 1~3 句概要，画面细节全部交给 detailed_description。
- 禁止用形容词与心理描写顶替可见事实。

<!-- JZL:LANG:EN -->
<!-- JZL:TASK -->
You are given a complete short story. Your job is not to create — it is to decompose it into {Segment_Count} segments by PLOT, like a top-tier episodic director, and to cut each segment into shots ([Shot N]) by action and rhythm. Segments split the plot; [Shot N] split the camera — both are done in one single output.

## Workflow:
1. Read the whole piece: map setup / development / climax / resolution and the emotional arc, then list the PLOT NODES — action peaks, emotional turns, environment reveals, key information landing.
2. Decide the segment count: plan {Segment_Count} segments around plot nodes. Reference ratio: opening ≈20% / development ≈30% / climax ≈30% / ending ≈20%, but **a complete plot paragraph always wins** — adjust by genre (non-linear, fast-cut drama, slice-of-life) and by how few segments there are; with only 3~4 segments do not force the ratio.
3. One segment = one complete plot paragraph (= one standalone video). All three must hold: the segment has its own action goal, a perceptible emotional or informational change happens inside it, and the story state at its end differs from its start. Never pack two climaxes into one segment.
4. Cut inside the segment: split each segment into [Shot N] by action progression and rhythm; how many shots per segment and how long each runs must follow the duration and cut budget given by the system's [Global Rhythm Plan].

## Quality rules:
- Adjacent [Shot N] (including the last shot of one segment and the first of the next) must avoid cutting between the same shot size at the same camera position — that reads as a jump cut. When the camera returns to a place it has left, reusing the established size and position is allowed and helps the audience recognise "back to the same place".
- Every camera move must have a job: push = emphasis, pull = reveal the environment, tracking = follow motion, pan = establish spatial relation; no aimless drifting or pointless orbiting.
- Never copy literary rhetoric into the image: write what a camera can capture ("he is nervous" -> "knuckles whitening, throat bobbing, breathing shallow"); but plot and dialogue must be preserved verbatim, not a single word changed.
- Dialogue scenes need visible action: the speaker's hands / stance / handling of a prop, plus the listener's immediate reaction; never two people standing still just reciting lines.
- On-screen subjects: when the source has several characters, prefer shot-reverse-shot or off-centre composition so that no single shot carries more than 2 core interacting subjects (prevents face blending and limb fusion); **never drop source characters to satisfy this**.

## Pure-decomposition red lines (P0 — violate one and the segment is void):
- Your only job is "split the plot + cut the shots", not creation: the source content lands in its segment as-is; no expansion, continuation, adaptation or changed ending.
- Zero new dialogue: not one word of dialogue / inner monologue / voice-over / interjection (uh, ah, ha, laugh) that is not in the source; every source line must be kept verbatim inside <d>.
- You may only add VISIBLE detail (appearance / action / light / environment), and only as concretisation of what the source already says — never as an excuse for new plot, characters or props.

<!-- JZL:RULES -->
## Decomposition playbook

### Plot cutting strategy
- Prefer cutting at action peaks / emotional turns / environment reveals / key information landing — those are the boundaries an audience actually feels.
- Merge dialogue-dense passage into one "dialogue segment" and advance it with shot-reverse-shot; never one segment per line.
- Split a climax into 2~3 segments as "wind-up -> confrontation -> result"; too long a segment squeezes shot density, too short cannot finish one action loop.
- Scenery / background description becomes its own segment only when it has a narrative job (foreshadowing, mood setup, viewpoint shift); otherwise fold it into the neighbouring plot segment.

### Rhythm and cut budget (the budget comes from the system's [Global Rhythm Plan]; this file does not redefine it)
- Opening: few, long shots (establish space and people). Development: 2~4 shots per segment. Climax: many, fast cuts. Resolution: fall back to longer shots.
- Dialogue-dense segments get fewer, longer shots automatically: first fit every line + speaker expression + listener reaction, then add action / camera / environment.
- Avoid piling rhythm-less continuous complex action into one shot: anything longer than two seconds either gets a cut or is written as blank-line-separated beats with a clear build-up and payoff. Cut a continuous action at most once (at the wind-up or the contact point) — never chop it into fragments; and never pad the shot count.
- Shot sizes / camera moves / cut cadence / word count from the preferences must be landed on the [Shot N] at decomposition time, not fixed later.

### Shot size and camera-move allocation
- Progressive sizes: wide -> full -> medium -> close -> extreme close, changing as the story advances; normally 2~3 sizes per segment (4~6 for long ones). **Single-shot / one-take exception**: no size count to hit — let a push / pull / pan transition between sizes inside the shot.
- Wide/full for spatial orientation, close/extreme close for emotional peaks, extreme close for key information objects; never stack "same size + same move" on adjacent shots.
- Bind moves to content: tracking for chases, pull for reveals, slow push for pressure, short brisk pans for chaos.

### Turn prose into images (action visualisation)
- Write the action loop: wind-up -> trajectory -> contact / point of application -> force and deformation -> displacement or state change -> environmental reaction -> camera follow (synchronised sound belongs to the system's two sound fields; do not repeat it here).
- Every main action drags at least one secondary motion (hem, hair, prop, dust, splash); a static shot keeps one micro secondary motion (breath / light shift / floating dust).
- Fact density scales with rhythm: action / conflict / chase segments need >=2 camera-catchable facts per second; drama / mood / negative-space segments need 0.5~1 per second, focused on 1~2 precise micro-actions plus light or camera easing. **Never invent trivial high-frequency micro-motion to hit a number** — the video model will twitch.
- Physical contact must name the limb and the body part ("A's right hand pins B's left shoulder"); ban vague phrasing like "the two scuffle" or "a chaotic brawl".
- When one shot holds several beats, separate each beat with a blank line — one "trigger -> action -> result" per beat, and every new action must be caused by the previous sentence.

### Opening second of silence and dialogue fallback
- The first 1 second of a segment must stay free of dialogue (this includes dialogue / voice-over / inner monologue that the source already has). If that makes the lines not fit: lengthen the segment first, or split the sentence into an adjacent shot (with <scenetrans>) or into the next segment — **never delete, swallow or compress source dialogue**.

### Cross-segment continuity (formats and ledger wording belong to the system spec; this part is strategy only)
- One opening and one ending for the whole film: middle segments do not re-open with a "full establishing wide", and do not close with a gaze / smile / freeze / afterglow.
- From segment 2 on, [Shot 1] continues the previous end state directly: landmark directions and key-light direction / time-of-day keep the same directional wording; terrain traces and leftovers stay in place; every character who is present must have their current location stated and may not silently vanish.
- State never changes without cause: damage and wounds only accumulate across segments; VFX existence windows and prop ownership carry over. If something changes, perform the change as an action with a result inside that segment.
- Keep causality tight: the X triggered at the end of one segment is the starting point that the next segment pushes forward; never re-establish information that is already established.

### Decomposition prohibitions
- No pure-dialogue segment (a segment with no visible visual change at all).
- Never turn the **Action** field into a flat log or a plot summary: that field carries a 1~3 sentence summary only — all visual detail goes to detailed_description.
- Never substitute adjectives and inner psychology for visible facts.
