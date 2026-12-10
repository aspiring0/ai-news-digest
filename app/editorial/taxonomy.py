"""AIHOT 行业分类体系（从 AIHOT ``industry/taxonomy.ts`` 翻译为 Python 字面量，MIT）。

这个行业的分类体系：类别、标签词表、公司（主体）名录，以及防止张冠李戴的身份词典。
模型按这里的词表打标签，主题页（topics.json）按标签归类，筛选栏按类别分组。
换行业时：类别的 key 会出现在网址里（/all?category=…），上线后就不要再改；标签和名录可以随时增减。

翻译约定：TS 的 ``as const`` 数组 → tuple，``Record`` → dict，``RegExp`` → ``re.Pattern``。
未翻译：``TAG_DISPLAY``（飞书推送用）、``IDENTITY_CONTEXT_ALIASES``（第一期不用）、
``RELEASE`` / ``PLAIN_TERMS`` / ``ITEM_TYPES``（本期不需要）。
"""

from __future__ import annotations

import re

# ── 类别 ────────────────────────────────────────────────────────────────────────────────

# 网页上的类别（筛选栏、卡片角标、RSS 分类订阅）。key 是网址和接口里的身份，上线后不要改。
# section 是日报里的分节标题（几个类别可以共用一节，按这里的顺序排）；guide 告诉结构抽取模型这一类收什么、
# 和相邻类别的边界在哪（总的归类原则写在 prompts/structure.md 里）。
# commentary 标出评论类（教程、观点）：日报写过的事又有评论类的后续报道，只占一行快讯（报道它的信源够多时除外）。
# 没归上类的资料在日报里放进第一个 key 为 industry 的类别所在的节（没有就放最后一节）。
# tagColor 是飞书推送卡片里跟在标题后面的这一类小标签的颜色（飞书 text_tag 的颜色名）。
# feedLabel 是分类 RSS 标题里的名字（不写就用 label）。公开接口、RSS 和 MCP 里要把一类并进另一类发布，
# 写在站点设置里（site/site.ts 的 PUBLIC_CATEGORIES）。
CATEGORIES: list[dict] = [
    {
        "key": "ai-models",
        "tagColor": "indigo",
        "label": "模型",
        "feedLabel": "AI 模型",
        "section": "模型发布/更新",
        "guide": "模型本身的发布、版本、权重开放、能力或价格变化，以及既有榜单上的模型成绩。公布一次跑分不是发布新基准，也不是教程。",
    },
    {
        "key": "ai-products",
        "tagColor": "turquoise",
        "label": "产品",
        "feedLabel": "AI 产品",
        "section": "产品发布/更新",
        "guide": "可使用的 AI 产品、功能、应用、工具、API、平台和工程组件的发布更新。模型厂商发布的推理框架、算子库、硬件适配组件仍是产品，不能因为厂商名归成模型。",
    },
    {
        "key": "industry",
        "tagColor": "orange",
        "label": "行业",
        "feedLabel": "行业动态",
        "section": "行业动态",
        "guide": "已发生的公司经营、融资并购、人事、合作、诉讼、政策、真实安全事故及调查进展。新闻由当事人发帖、带有态度，也不因此变成观点。",
    },
    {
        "key": "paper",
        "tagColor": "violet",
        "label": "论文",
        "feedLabel": "论文",
        "section": "论文研究",
        "guide": "以新研究方法、实验设计与发现为核心的论文、技术报告、新基准或研究数据集。系统性红队实验属于研究；既有榜单成绩归模型，真实事故的新闻调查归行业。",
    },
    {
        "key": "tip",
        "tagColor": "green",
        "label": "教程",
        "section": "技巧与观点",
        "guide": "读者可以照着使用的方法、提示词、工具用法、工程实践复盘与技术讲解。重点是可复用的做法；单纯发布工具归产品，只有态度和预测而无做法归观点。",
        "commentary": True,
    },
    {
        "key": "opinion",
        "tagColor": "purple",
        "label": "观点",
        "section": "技巧与观点",
        "guide": "重点是作者的解释、判断、主张、预测、评论或访谈观点。讨论市场不自动归行业，作者是名人不自动归观点。",
        "commentary": True,
    },
]

# ── 标签词表 ────────────────────────────────────────────────────────────────────────────

# 每篇资料的第一个标签必须是这些“分类标签”之一。
CATEGORY_TAGS: tuple[str, ...] = (
    "产品更新", "模型发布", "论文/研究", "开源/仓库", "教程/实践", "现象/趋势", "大佬观点", "评测/基准", "安全/对齐", "行业动态", "政策/监管",
    "非AI/通用工具", "其他",
)

# 可选的主题标签。
TOPIC_TAGS: tuple[str, ...] = (
    "Agent", "编码", "推理", "多模态", "语音", "视频", "图像生成", "RAG", "端侧", "数据/训练", "搜索", "部署/工程", "开源生态", "具身智能", "MCP/工具调用",
)

# 可选的实体标签（公司、机构、平台）。
ENTITY_TAGS: tuple[str, ...] = (
    "OpenAI", "Anthropic", "DeepSeek", "DeepMind", "Google", "Meta", "Microsoft", "xAI", "Hugging Face", "GitHub", "arXiv",
)

# 模型常写的近义词，统一成词表里的写法。
TAG_SYNONYMS: dict[str, str] = {
    "教程/玩法": "教程/实践", "技巧/最佳实践": "教程/实践", "合作/生态": "行业动态", "融资/收购": "行业动态", "公司动态": "行业动态",
    "合作": "行业动态", "生态": "行业动态", "融资": "行业动态", "收购": "行业动态", "投资": "行业动态", "并购": "行业动态",
    "政策": "政策/监管", "监管": "政策/监管", "法规": "政策/监管", "安全": "安全/对齐", "对齐": "安全/对齐",
    "论文": "论文/研究", "研究": "论文/研究", "paper": "论文/研究", "papers": "论文/研究",
    "open-source": "开源/仓库", "开源": "开源/仓库", "仓库": "开源/仓库", "repo": "开源/仓库",
    "教程": "教程/实践", "玩法": "教程/实践", "指南": "教程/实践", "技巧": "教程/实践", "最佳实践": "教程/实践", "实践": "教程/实践",
    "产品": "产品更新", "更新": "产品更新", "发布": "模型发布", "模型": "模型发布", "趋势": "现象/趋势", "现象": "现象/趋势", "观点": "大佬观点",
    "视频生成": "视频", "非ai": "非AI/通用工具", "non-ai": "非AI/通用工具", "通用工具": "非AI/通用工具", "工程工具": "非AI/通用工具",
    "安全扫描": "非AI/通用工具", "devops": "非AI/通用工具", "行业": "行业动态", "动态": "行业动态",
}

# ── 公司与主体 ──────────────────────────────────────────────────────────────────────────

# 公司主题：id → 显示名、卡片上显示的标签（None 表示只用 entity:<id> 归类）、别名。
# aliases 给结构抽取模型看；orgNames 是这家公司发消息时开头用的组织名（公司、实验室、团队），
# 在它自己的主题页上读者知道说的是谁，可以省去；otherNames 是公司的其他称呼（官方账号名、子品牌）。
# 所有这些名字都用来认出说的是哪家公司，比如把事实的主体对到发布方。
ENTITIES: dict[str, dict] = {
    "world-labs": {"name": "World Labs", "displayTag": None, "aliases": ["World Labs"]},
    "thinking-machines": {"name": "Thinking Machines Lab", "displayTag": None, "aliases": ["Thinking Machines"]},
    "amd": {"name": "AMD", "displayTag": None, "aliases": ["AMD", "Advanced Micro Devices"]},
    "openai": {"name": "OpenAI", "displayTag": "OpenAI", "aliases": ["OpenAI", "ChatGPT", "Sora", "Codex", "GPT"], "orgNames": ["OpenAI"], "otherNames": ["OpenAI Developers"]},
    "anthropic": {"name": "Anthropic", "displayTag": "Anthropic", "aliases": ["Anthropic", "Claude"], "orgNames": ["Anthropic"], "otherNames": ["Claude Code"]},
    "google": {"name": "Google", "displayTag": "Google", "aliases": ["Google", "DeepMind", "Gemini", "谷歌"], "orgNames": ["Google DeepMind", "Google Research", "Google", "DeepMind", "谷歌"], "otherNames": ["Google AI", "Google Labs", "Google Cloud"]},
    "deepseek": {"name": "DeepSeek", "displayTag": "DeepSeek", "aliases": ["DeepSeek", "深度求索"], "orgNames": ["DeepSeek", "深度求索"]},
    "qwen": {"name": "千问 Qwen", "displayTag": None, "aliases": ["Qwen", "通义", "阿里"], "orgNames": ["通义千问", "通义实验室", "阿里巴巴", "阿里云", "阿里", "Qwen Team", "Qwen", "Alibaba"], "otherNames": ["千问", "千问APP", "Alibaba Cloud"]},
    "kimi": {"name": "月之暗面 / Kimi", "displayTag": None, "aliases": ["Kimi", "月之暗面", "Moonshot", "Kimi / 月之暗面"], "orgNames": ["Moonshot AI", "月之暗面", "Kimi"]},
    "minimax": {"name": "MiniMax", "displayTag": None, "aliases": ["MiniMax", "海螺"], "orgNames": ["MiniMax", "稀宇科技"]},
    "zhipu": {"name": "智谱 GLM", "displayTag": None, "aliases": ["智谱", "GLM", "Z.ai"], "orgNames": ["智谱AI", "智谱", "Zhipu AI", "Z.ai"], "otherNames": ["Zhipu"]},
    "xai": {"name": "xAI", "displayTag": "xAI", "aliases": ["xAI", "Grok"], "orgNames": ["SpaceX Super Intelligence", "SpaceXAI", "SpaceXSI", "xAI"], "otherNames": ["Grok Bot"]},
    "meta": {"name": "Meta", "displayTag": "Meta", "aliases": ["Meta", "Llama"], "orgNames": ["Meta Superintelligence Labs", "Meta AI", "Meta"], "otherNames": ["AI at Meta", "Muse"]},
    "microsoft": {"name": "Microsoft", "displayTag": "Microsoft", "aliases": ["Microsoft", "微软", "Copilot"], "orgNames": ["Microsoft Research", "Microsoft AI", "Microsoft", "微软"]},
    "nvidia": {"name": "NVIDIA", "displayTag": None, "aliases": ["NVIDIA", "英伟达"], "orgNames": ["NVIDIA", "英伟达"]},
    "hugging-face": {"name": "Hugging Face", "displayTag": "Hugging Face", "aliases": ["Hugging Face"], "orgNames": ["Hugging Face", "HuggingFace"]},
    "cursor": {"name": "Cursor", "displayTag": None, "aliases": ["Cursor", "Anysphere"], "orgNames": ["Cursor"]},
    "openrouter": {"name": "OpenRouter", "displayTag": None, "aliases": ["OpenRouter"], "orgNames": ["OpenRouter"]},
}

# 身份词典：摘要和标题里出现的公司，必须在原文里也出现过，否则退回原标题、丢掉摘要（防止模型张冠李戴）。
# 行业没有这个问题时可以留空数组。
#
# 每条含三组字段：
# - ``patterns``：权威匹配规则（TS RegExp 直译，/i 对应 re.IGNORECASE）；
# - ``aliases``：同一主体的纯文本写法，供只需要字符串包含判断的地方使用；
# - ``id`` / ``name``：主体 id 与展示名。
IDENTITY_LEXICON: list[dict] = [
    {"id": "openai", "name": "OpenAI", "patterns": (re.compile(r"openai|chatgpt|\bgpt-?[o\d]|\bsora\b|\bcodex\b", re.IGNORECASE),), "aliases": ["OpenAI", "ChatGPT", "Sora", "Codex", "GPT"]},
    {"id": "anthropic", "name": "Anthropic", "patterns": (re.compile(r"anthropic|\bclaude\b", re.IGNORECASE), re.compile(r"\b(?:opus|sonnet|haiku)\s*\d+(?:[.\-]\d+)*\b", re.IGNORECASE), re.compile(r"\bfable\s*\d+(?:[.\-]\d+)*\b|\bmythos\b", re.IGNORECASE)), "aliases": ["Anthropic", "Claude", "Opus", "Sonnet", "Haiku", "Fable", "Mythos"]},
    {"id": "google", "name": "Google / Gemini", "patterns": (re.compile(r"google|deepmind|\bgemini\b|notebooklm|\bveo\s?\d|\bAlphaFold\b|\bAMIE\b", re.IGNORECASE),), "aliases": ["Google", "DeepMind", "Gemini", "NotebookLM", "Veo", "AlphaFold", "AMIE"]},
    {"id": "deepseek", "name": "DeepSeek", "patterns": (re.compile(r"deepseek|深度求索", re.IGNORECASE),), "aliases": ["DeepSeek", "深度求索"]},
    {"id": "xai", "name": "xAI / Grok", "patterns": (re.compile(r"\bxai\b|\bgrok\b", re.IGNORECASE),), "aliases": ["xAI", "Grok"]},
    {"id": "meta", "name": "Meta / Llama", "patterns": (re.compile(r"\bMeta\b"), re.compile(r"\bmeta\s?ai\b|\bllama\b", re.IGNORECASE)), "aliases": ["Meta", "Llama"]},
    {"id": "microsoft", "name": "Microsoft / Copilot", "patterns": (re.compile(r"microsoft|copilot|微软", re.IGNORECASE),), "aliases": ["Microsoft", "Copilot", "微软"]},
    {"id": "nvidia", "name": "NVIDIA", "patterns": (re.compile(r"nvidia|英伟达|\bnemotron\b|\bnemo\b|\bblackwell\b|\brubin(?:\s+ultra)?\b|\bcuda\b", re.IGNORECASE),), "aliases": ["NVIDIA", "英伟达", "Nemotron", "Nemo", "Blackwell", "Rubin", "CUDA"]},
    {"id": "qwen", "name": "千问 Qwen", "patterns": (re.compile(r"\bqwen|通义|千问", re.IGNORECASE),), "aliases": ["Qwen", "通义", "千问"]},
    {"id": "hugging-face", "name": "Hugging Face", "patterns": (re.compile(r"hugging\s?face", re.IGNORECASE),), "aliases": ["Hugging Face"]},
    {"id": "cursor", "name": "Cursor", "patterns": (re.compile(r"\bCursor\b"),), "aliases": ["Cursor"]},
    {"id": "kimi", "name": "月之暗面 / Kimi", "patterns": (re.compile(r"\bkimi\b|月之暗面|\bmoonshot\s?ai\b", re.IGNORECASE),), "aliases": ["Kimi", "月之暗面", "Moonshot AI"]},
    {"id": "openrouter", "name": "OpenRouter", "patterns": (re.compile(r"openrouter", re.IGNORECASE),), "aliases": ["OpenRouter"]},
    {"id": "minimax", "name": "MiniMax", "patterns": (re.compile(r"minimax", re.IGNORECASE),), "aliases": ["MiniMax"]},
    {"id": "zhipu", "name": "智谱 GLM", "patterns": (re.compile(r"智谱|\bglm-?[4-9]", re.IGNORECASE),), "aliases": ["智谱", "GLM"]},
    {"id": "hunyuan", "name": "腾讯混元", "patterns": (re.compile(r"混元|hunyuan", re.IGNORECASE),), "aliases": ["腾讯混元", "混元", "Hunyuan"]},
    {"id": "doubao", "name": "字节豆包", "patterns": (re.compile(r"豆包|doubao|字节跳动|bytedance", re.IGNORECASE),), "aliases": ["字节豆包", "豆包", "Doubao", "字节跳动", "ByteDance"]},
    {"id": "mistral", "name": "Mistral", "patterns": (re.compile(r"mistral", re.IGNORECASE),), "aliases": ["Mistral"]},
    {"id": "perplexity", "name": "Perplexity", "patterns": (re.compile(r"\bPerplexity\b"),), "aliases": ["Perplexity"]},
    {"id": "runway", "name": "Runway", "patterns": (re.compile(r"\brunway\b", re.IGNORECASE),), "aliases": ["Runway"]},
    {"id": "suno", "name": "Suno", "patterns": (re.compile(r"\bsuno\b", re.IGNORECASE),), "aliases": ["Suno"]},
    {"id": "midjourney", "name": "Midjourney", "patterns": (re.compile(r"midjourney", re.IGNORECASE),), "aliases": ["Midjourney"]},
    {"id": "stability-ai", "name": "Stability AI", "patterns": (re.compile(r"stability\s?ai", re.IGNORECASE),), "aliases": ["Stability AI"]},
    {"id": "elevenlabs", "name": "ElevenLabs", "patterns": (re.compile(r"eleven\s?labs", re.IGNORECASE),), "aliases": ["ElevenLabs"]},
    {"id": "vllm", "name": "vLLM", "patterns": (re.compile(r"\bvllm\b", re.IGNORECASE),), "aliases": ["vLLM"]},
    {"id": "ollama", "name": "Ollama", "patterns": (re.compile(r"\bollama\b", re.IGNORECASE),), "aliases": ["Ollama"]},
    {"id": "windsurf", "name": "Windsurf", "patterns": (re.compile(r"windsurf", re.IGNORECASE),), "aliases": ["Windsurf"]},
    {"id": "devin", "name": "Devin", "patterns": (re.compile(r"\bdevin\b", re.IGNORECASE),), "aliases": ["Devin"]},
    {"id": "manus", "name": "Manus", "patterns": (re.compile(r"\bmanus\b", re.IGNORECASE),), "aliases": ["Manus"]},
    {"id": "apple", "name": "Apple AI", "patterns": (re.compile(r"\bapple\s?(intelligence|silicon|ai)\b|苹果(智能|\s?AI)", re.IGNORECASE),), "aliases": ["Apple Intelligence", "Apple Silicon", "Apple AI", "苹果智能", "苹果 AI"]},
    {"id": "amazon", "name": "Amazon / AWS", "patterns": (re.compile(r"amazon|\baws\b|亚马逊", re.IGNORECASE),), "aliases": ["Amazon", "AWS", "亚马逊"]},
    {"id": "baidu", "name": "百度文心", "patterns": (re.compile(r"百度|baidu|文心|\bernie\s?bot\b", re.IGNORECASE),), "aliases": ["百度", "Baidu", "文心", "ERNIE Bot"]},
]

# 这些域名上的文章，发布方就是对应的公司（托管平台如 GitHub、arXiv 不算）。
PUBLISHER_DOMAINS: list[dict] = [
    {"entityId": "openai", "domains": ("openai.com",)},
    {"entityId": "anthropic", "domains": ("anthropic.com", "claude.com")},
    {"entityId": "google", "domains": ("deepmind.google", "ai.google", "blog.google")},
    {"entityId": "deepseek", "domains": ("deepseek.com",)},
    {"entityId": "xai", "domains": ("x.ai",)},
    {"entityId": "meta", "domains": ("ai.meta.com",)},
    {"entityId": "microsoft", "domains": ("microsoft.com",)},
    {"entityId": "nvidia", "domains": ("nvidia.com",)},
    {"entityId": "qwen", "domains": ("qwen.ai",)},
    {"entityId": "cursor", "domains": ("cursor.com",)},
    {"entityId": "openrouter", "domains": ("openrouter.ai",)},
]

# 模型允许输出的完整标签白名单：分类标签 + 主题标签 + 实体标签。
ALLOWED_TAGS: frozenset[str] = (
    frozenset(CATEGORY_TAGS) | frozenset(TOPIC_TAGS) | frozenset(ENTITY_TAGS)
)
