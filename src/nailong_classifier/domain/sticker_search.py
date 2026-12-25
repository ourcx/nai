"""从已有描述提取角色、情绪和场景，给找图提供可解释的本地匹配。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# 同一组表达共享检索标签，原始描述和图中文字仍参与精确匹配。
FACETS = {
    "emotion": {
        "疲惫": (
            "疲惫",
            "累了",
            "好累",
            "困了",
            "困倦",
            "疲倦",
            "没精神",
            "瘫",
            "躺平",
            "不想上班",
        ),
        "无语": ("无语", "翻白眼", "白眼", "无话可说", "语塞", "无奈"),
        "阴阳怪气": ("阴阳怪气", "阴阳", "嘲讽", "讽刺", "冷笑", "假笑", "呵呵"),
        "生气": ("生气", "愤怒", "暴怒", "气死", "发火", "暴躁", "怒吼"),
        "难过": ("难过", "伤心", "委屈", "哭", "流泪", "emo", "破防"),
        "开心": ("开心", "高兴", "快乐", "大笑", "爆笑", "哈哈", "笑得"),
        "害怕": ("害怕", "恐惧", "瑟瑟发抖", "惊恐", "慌张"),
        "震惊": ("震惊", "惊讶", "惊呆", "目瞪口呆", "瞪大眼"),
        "可爱": ("可爱", "卖萌", "撒娇", "软萌", "萌萌"),
        "尴尬": ("尴尬", "社死", "脚趾抠地", "汗流浃背"),
    },
    "scene": {
        "工作": ("上班", "下班", "加班", "打工", "工作", "搬砖", "摸鱼", "开会", "周一"),
        "庆祝": ("庆祝", "恭喜", "祝贺", "生日", "过年", "撒花", "好耶"),
        "吃饭": ("吃饭", "干饭", "鸡腿", "饿了", "美食", "开饭", "吃东西"),
        "睡觉": ("睡觉", "晚安", "睡了", "午睡", "赖床", "打瞌睡"),
        "学习": ("学习", "考试", "作业", "上课", "复习", "挂科"),
        "感谢": ("感谢", "谢谢", "感恩", "多谢"),
        "拒绝": ("拒绝", "不行", "不要", "不干", "休想"),
        "求助": ("求助", "求求", "拜托", "救救", "帮帮", "求饶"),
    },
    "action": {
        "躺着": ("躺", "瘫", "趴着"),
        "鼓掌": ("鼓掌", "拍手"),
        "点头": ("点头", "同意", "赞同"),
        "摇头": ("摇头", "摆手"),
        "跳舞": ("跳舞", "扭动", "蹦迪"),
        "拥抱": ("拥抱", "抱抱", "贴贴"),
    },
}
ROLE_ALIASES = {"nailong": ("奶龙",), "naiwa": ("奶蛙", "奶娃")}


@dataclass(frozen=True)
class SearchDocument:
    id: int
    description: str
    label: str


def normalize(value: str) -> str:
    value = re.sub(r"[\W_]+", "", value.casefold())
    for filler in ("来一张", "找一张", "给我", "表情包", "表情", "图片"):
        value = value.replace(filler, "")
    return value


def _facets(text: str) -> dict[str, set[str]]:
    text = text.replace("不开心", "难过").replace("不高兴", "难过")
    return {
        category: {
            tag for tag, aliases in groups.items() if any(alias in text for alias in aliases)
        }
        for category, groups in FACETS.items()
    }


def _roles(text: str) -> set[str]:
    return {
        role for role, aliases in ROLE_ALIASES.items() if any(alias in text for alias in aliases)
    }


def rank_documents(
    query: str,
    documents: list[SearchDocument],
    *,
    refinement: str = "",
) -> list[int]:
    query, refinement = normalize(query), normalize(refinement)
    if not query or not documents:
        return []
    roles = _roles(refinement) or _roles(query)
    wanted = _facets(query)
    # “更阴阳怪气一点”替换情绪要求，但保留“上班”等原来的使用场景。
    refined = _facets(refinement)
    for category, tags in refined.items():
        if tags:
            wanted[category] = tags
    descriptions = [normalize(doc.description) for doc in documents]
    text_query = query + refinement
    vectors = TfidfVectorizer(analyzer="char", ngram_range=(1, 3), sublinear_tf=True)
    matrix = vectors.fit_transform([text_query, *descriptions])
    similarities = cosine_similarity(matrix[:1], matrix[1:]).ravel()
    ranked = []
    for doc, description, similarity in zip(documents, descriptions, similarities, strict=True):
        if roles and not (roles & (_roles(description) | {doc.label})):
            continue
        actual = _facets(description)
        if refinement and wanted["scene"] and not (wanted["scene"] & actual["scene"]):
            continue
        if any(tags and not (tags & actual[category]) for category, tags in refined.items()):
            continue
        hits = sum(bool(tags & actual[category]) for category, tags in wanted.items() if tags)
        required = sum(bool(tags) for tags in wanted.values())
        exact = query in description and (not refinement or refinement in description)
        # 有明确情绪/场景时，只有角色名字相同不能算命中。
        if not exact and ((required and not hits) or (not required and similarity < 0.12)):
            continue
        coverage = hits / required if required else 0.0
        ranked.append(((exact, coverage, float(similarity), -doc.id), doc.id))
    ranked.sort(reverse=True)
    return [asset_id for _, asset_id in ranked]
