"""Local retrieval for fictional desk instructions. Accept only scrubbed text."""
from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
import re
import unicodedata

import asyncpg

_CSV = Path(__file__).resolve().parents[1] / "fixtures" / "policy.csv"
_CITIES = ("岚汐", "雾屿")
# Each topic has two independent concept dimensions. The source prototype uses
# both; a question may name either or both. No remote embeddings or completions.
_TERMS = {
    "time": (
        "几点 几时 什么时候 啥时候 啥时 何时 哪个时间 哪会儿 哪时 几点钟",
        "时间 时段 时间段 开放时间 工作时间 受理时间 营业时间 办理时间 营业时段 开放时段 营业到 开放到 几点到几点",
    ),
    "material": (
        "材料 资料 凭据 凭证 证件 东西 文件 单据 物品 证明 手续",
        "要带 需带 带什么 带些 带哪 带啥 带点 带上 携带 准备 出示 拿什么 拿啥 要拿 带的 带去 拿上 携什么 给人看 给工作人员看",
    ),
    "meet": (
        "集合点 集合地 集合处 集合位置 集合地点 集中点 碰头点 会合点 汇合点 见面点 报到点 签到点",
        "集合 汇合 会合 碰头 碰面 见面 集中 集结 到哪报到 去哪报到 在哪报到 到哪签到 在哪签到 在哪里报到 在哪里签到 去哪里签到 去哪里报到 哪个亭子",
    ),
    "delay": (
        "迟到 晚到 迟了 晚了 来晚 到晚 来迟 到迟 迟点到 晚点到 晚一点到 晚些到 迟一些到",
        "没赶上 未赶上 不能准时 没能准时 未能准时 无法准时 不能按时 未能按时 没能按时 无法按时 赶不上 赶不及 误点 误了 来不及 过点 错过预约 错过时间 错过预约时间 超时 迟到联系 迟到处理",
    ),
}
_LEXICON = {
    phrase: (topic, 2 * pos + group)
    for pos, (topic, groups) in enumerate(_TERMS.items())
    for group, words in enumerate(groups)
    for phrase in words.split()
}
# Require full lexical coverage. Unrecognised clauses, revision overrides,
# other cities, numbers and new policy assertions must not disappear as noise.
_CONTEXT = """
你好 您好 你好呀 你好啊 嗨 请 请问 问下 问问 问一下 问个 请问一下 麻烦 劳烦 帮忙查一下 请教 打听 想问 想问下
方便 咱 大家 想 打算 介绍 介绍下 讲讲 讲 讲下 想了解 了解 想知道 帮忙 帮我 告诉 告知 说说 说下 说一下 查查 查下 看看 确认 一下
谢谢 谢了 多谢 您 你 咱们 我们 我 自己 这边 这儿 那边 那儿 这里 那里 这个 那个
到站 到场 现场 站点 去站点 报到 签到 登记 咨询 咨询处 咨询点 窗口 柜台 办理 服务 服务台 随身 提前 预约 约好 到时候 时 前
开放 开门 营业 受理 接待 上班 开始 结束 关门 下班 开 关 提供
目前 当前 现在 最新 最新版 现行 本次 一般 通常 正常 规定 指引 要求 具体 大概
哪个 何处 哪里 哪儿 什么地方 什么位置 地方 地点 位置 地址 方位 何地 怎么走 怎么找
什么 些什么 哪些 哪样 哪种 怎样 怎么办 咋办 如何 怎么 咋 处理 做 应对 操作 解决
联系 找 通知 告诉 谁 哪位 哪边 给 向 对 方 能否 可否 先 首先 应该 该 需要 须 需 应
要 一定 必须 得 会 可以 能 是否 是不是 只 只需 若是 若 如果 万一 假如 可能 已经
一点 有点 一会儿 一会 些 点 之后 以后 后 刚 到达 抵达 过去 过来 参加
去 来 在 从 到 是 有 为 哪 啥 和 与 及 还 又 个 的 了 些 呢 吗 嘛 啊 呀 么 吧 哈 哦
""".split()
# Restricted modifiers can explain a topic but cannot trigger it alone.
# In particular an appointment time is the object of a missed appointment,
# not an independent question about the opening hours of the desk.
_MODIFIERS = {
    "time": "哪段 哪一段 安排 合适 适合 接受 怎么定 如何定 怎么安排",
    "material": "核对 核验 查验 验证 确认预约 成功 好了 就行 就够 看",
    "meet": "哪个点 什么样 什么样子 样子 特征 叫 名字 辨认 识别 标志 外观 颜色 形状",
    "delay": "约定时间 预约时间 路上 耽误 堵车 遇上 碰上 快 不小心 跟 说 应当 方式 流程 办法",
}
_RESTRICTED = {w: topic for topic, words in _MODIFIERS.items() for w in words.split()}
_VOCAB = set(_CONTEXT) | set(_LEXICON) | set(_RESTRICTED)
_WORDS = re.compile("|".join(map(re.escape, sorted(_VOCAB, key=lambda w: (-len(w), w)))))
_TRIM = re.compile(r"[\s?！!？。，,、.：:~～]+")


def _vec(bits: set[int]) -> str:
    return "[" + ",".join("1" if i in bits else "0" for i in range(8)) + "]"


def _parse(city: str, text: str) -> tuple[list[str], str] | None:
    if city not in _CITIES or not isinstance(text, str) or not 1 <= len(text) <= 256:
        return None
    q = _TRIM.sub("", unicodedata.normalize("NFKC", text))
    if q.count(city) > 1 or any(c in q for c in _CITIES if c != city):
        return None
    q = q.replace(city, "")
    if any(q.endswith(t) for t in ("可以吗", "行吗", "能吗", "允许吗")):
        return None
    found = set()
    contexts = set()
    offset = 0
    while offset < len(q):
        match = _WORDS.match(q, offset)
        if match is None:
            return None
        word = match.group()
        if word in _LEXICON:
            found.add(word)
        if word in _RESTRICTED:
            contexts.add(_RESTRICTED[word])
        offset = match.end()
    if len({_LEXICON[w][0] for w in found}) != 1:
        return None
    topic = _LEXICON[next(iter(found))][0]
    if contexts - {topic}:
        return None
    if topic != "meet" and any(x in q for x in ("在哪", "何处", "哪里", "哪儿", "地址", "地点", "位置")):
        return None
    if topic != "delay" and any(x in q for x in ("怎么办", "咋办", "处理", "联系谁", "通知谁")):
        return None
    return sorted(found), _vec({_LEXICON[w][1] for w in found})


def _rows():
    with _CSV.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    needed = {(c, v, t) for c in _CITIES for v in ("v1", "v2") for t in _TERMS}
    for row in rows:
        city, doc, version, topic, answer_text = (
            row[key] for key in ("city", "doc", "version", "topic", "answer")
        )
        key = city, version, topic
        if key not in needed or doc != city + "到站指引" or not answer_text.strip():
            raise ValueError("invalid or duplicate policy record")
        needed.remove(key)
        start = date.fromisoformat(row["valid_from"])
        end = date.fromisoformat(row["valid_until"]) if row["valid_until"] else None
        words = sorted(w for w, (t, _) in _LEXICON.items() if t == topic)
        yield city, doc, version, topic, answer_text, start, end, words, _vec(
            {_LEXICON[w][1] for w in words}
        )
    if needed:
        raise ValueError("incomplete policy fixture")


async def init(conn: asyncpg.Connection) -> None:
    records = list(_rows())
    async with conn.transaction():
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS reed_policy (
              city text NOT NULL, doc text NOT NULL, version text NOT NULL,
              topic text NOT NULL, excerpt text NOT NULL, valid_from date NOT NULL,
              valid_until date, keywords text[] NOT NULL, embedding vector(8) NOT NULL,
              PRIMARY KEY(city,version,topic), CHECK(valid_until > valid_from)
            )
        """)
        for record in records:
            status = await conn.execute("""
                INSERT INTO reed_policy AS p
                    (city,doc,version,topic,excerpt,valid_from,valid_until,keywords,embedding)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::text::vector(8))
                ON CONFLICT (city,version,topic) DO UPDATE
                SET keywords=excluded.keywords, embedding=excluded.embedding
                WHERE (p.doc,p.excerpt,p.valid_from,p.valid_until)
                  IS NOT DISTINCT FROM
                      (excluded.doc,excluded.excerpt,excluded.valid_from,excluded.valid_until)
            """, *record)
            if status != "INSERT 0 1":
                raise ValueError("existing source revision differs from fixture")


async def answer(conn: asyncpg.Connection, city: str, text: str) -> dict | None:
    query = _parse(city, text)
    if query is None:
        return None
    words, vector = query
    # The query carries only fixed vocabulary (no conversation text). Reject
    # overlapping revisions, even if only one has a high similarity score.
    matches = await conn.fetch("""
        WITH active AS (
            SELECT *, count(*) OVER (PARTITION BY city,topic) AS revisions
            FROM reed_policy
            WHERE city=$1 AND valid_from <= CURRENT_DATE
              AND (valid_until IS NULL OR CURRENT_DATE < valid_until)
        ), ranked AS (
            SELECT topic, excerpt AS answer, doc, version,
                   1 - (embedding <=> $3::text::vector(8)) AS similarity,
                   cardinality(ARRAY(
                     SELECT unnest(keywords) INTERSECT SELECT unnest($2::text[])
                   )) AS hits
            FROM active
            WHERE revisions=1 AND keywords && $2::text[]
        )
        SELECT topic,answer,doc,version FROM ranked
        WHERE similarity >= 0.70 AND hits=cardinality($2::text[])
        ORDER BY similarity DESC,hits DESC LIMIT 2
    """, city, words, vector)
    return dict(matches[0]) if len(matches) == 1 else None
