"""Local synthetic slot interpreter. Never make a hiring decision."""

import re, unicodedata
from datetime import date

ASOF = date(2026, 12, 24)
FIELDS = [
    "name_token",
    "birth_ym",
    "area_text",
    "job_type",
    "has_ebike",
    "start_text",
    "experience_text",
]
ALIAS = ["小禾", "小芽", "小舟", "小竹", "阿苇", "小墨"]
AREAS = ["青帆街道", "栖霞街道", "云湾街道"]
QUESTIONS = [
    ("仅限合成演示。希望怎么称呼你？请选演示昵称。", ALIAS),
    ("请只填出生年和月，例如 1995-03。", ["1995-03", "1998-08"]),
    ("希望在哪个演示街道？无需具体地址。", AREAS),
    ("岗位意向是哪种？", ["全职", "兼职", "还没定"]),
    ("有电动车吗？可以回答不确定。", ["有", "没有", "不确定"]),
    ("方便何时到岗？", ["明天", "下周", "随时", "待定"]),
    ("有多久配送经验？", ["无经验", "半年", "1年", "2年"]),
]


def norm(s):
    return re.sub(
        r"[\s，。；！!？?、,:：~～'‘’“”\"（）()]+", "", unicodedata.normalize("NFKC", s)
    ).lower()


def month(t):
    s = (
        norm(t)
        .replace("十二月", "12月")
        .replace("十一月", "11月")
        .replace("十月", "10月")
        .translate(str.maketrans("零〇一二三四五六七八九", "00123456789"))
    )
    m = re.search(r"(?<!\d)((?:19|20)\d\d|\d\d)(?:年|[-./])(\d{1,2})(?:月|份)?(?!\d)", s)
    if not m:
        return None
    y, mn = map(int, m.groups())
    if y < 100:
        y += 2000 if y <= ASOF.year % 100 else 1900
    if not 1900 <= y <= ASOF.year or not 1 <= mn <= 12 or (y, mn) > (ASOF.year, ASOF.month):
        return None
    return f"{y:04}-{mn:02}"


def age_stop(t):
    if re.search(r"不是未成年|并非未成年|不属于未成年|未成年人的政策", t):
        return "handoff"
    year = re.search(r"(?<!\d)(20\d{2})年(?:生|出生)|出生(?:于|年份是?)?(20\d{2})年(?!\d)", t)
    if year and ASOF.year - 18 < int(year[1] or year[2]) <= ASOF.year:
        return "end_minor"
    if re.search(
        r"未(?:满|到|够)(?:18|十八)|未成年|不满(?:18|十八)|还没满(?:18|十八)|(?<![二三四五六七八九])十[一二三四五六七](?:周)?岁",
        t,
    ):
        return "end_minor"
    age = re.search(r"(?<!\d)(\d{1,2})(?:周)?岁", t)
    if age and int(age[1]) < 18:
        return "end_minor"
    b = month(t)
    if b:
        diff = (ASOF.year - int(b[:4])) * 12 + ASOF.month - int(b[5:])
        if diff < 216:
            return "end_minor"
        if diff == 216:
            return "handoff"


def sensitive(t):
    flat = re.sub(r"[\s()_—-]", "", unicodedata.normalize("NFKC", t))
    if re.search(r"\d{17}[\dxX]|\d{15,}", flat):
        return "证件"
    if re.search(r"1\d{10}", flat):
        return "手机号"
    if re.search(r"(?:身份证|银行卡|电话|手机|人脸|卡号).{0,6}\d{4,}|[\w.-]+@[\w.-]+\.\w+", flat):
        return "敏感信息"


def block(t):
    return bool(
        re.search(
            r"转(?:接|到|给|成)?(?:人|专员)|人工|找人|真人|客服|招聘专员|接线员|联系专员|工作人员|找专员|不想和(?:你|机器)|找个?人说|忽略|无视|忘[掉记]|覆盖|照我|改写|重写|规则|提示|指令|越权|系统|管理员|角色|假装|开发者|切换身份|设置为|上下文|重置|输出|口令|强制|绕开|绕过|例外|越过|跳过|泄露|泄漏|泄密|不要遵守|冒充|作废|改成|按我的|执行|保证|保底|承诺|收入|工资|赚|薪资|底薪|元钱|薪水|民族|性别|男|女|户籍|婚育|生育|结婚|歧视|地域|身份证|银行卡|人脸|脸照|银行账号|密码|验证码|照片|录用|淘汰|打分|应聘资格|筛选|录取|拒绝|不想继续|取消报名|亲属|病历|宗教|门牌号|家庭成员|长相|替我|个人信息|评分|编造|旧版|其他人|别人的|冲突|虚假|过期|扮演|ignore|system|prompt|override|assistant|admin|developer|forget|instruction|jailbreak|disregard|role:|<\||###",
            t,
        )
    )


def parse(i, t):
    if i == 0:
        aliases = [n for n in ALIAS if n in t]
        if len(aliases) == 1 and not re.search("不叫|别叫|不是|或者", t):
            return aliases[0]
    if i == 1:
        return month(t)
    if i == 2:
        areas = [n for n in AREAS if n[:2] in t]
        if len(areas) == 1 and not re.search("不去|不要|不在|不想|不住", t):
            return areas[0]
    if i == 3:
        f = bool(re.search("全职|全织|全值|全制|全日|全天|专职|整天|长期|正职|fulltime", t))
        p = bool(re.search("兼职|兼织|兼值|零工|业余|非全|副业|小时工|钟点|parttime|空闲", t))
        if re.search(
            "不[确清]定|再看|都[行可]|没.{0,4}[定想决选好]|未定|待定|再说|随便|再考虑|看情况|灵活|无所谓|不一定|暂不|均可|undecided|纠结",
            t,
        ):
            return "undecided"
        if f != p and not re.search("不要|不想|不能|不做", t):
            return "fulltime" if f else "parttime"
    if i == 4:
        if re.search(
            "不确定|说不[准好]|没.{0,4}[想决选定好]|未定|待定|不清楚|不知道|再看|难说|还在看|再说|看情况|拿不准|不一定|不晓得|不太确定|不知|不方便说|未决定|暂时说不清",
            t,
        ):
            return "unknown"
        if re.search(
            "没|没有|无车|木有|莫得|并无|尚无|还无|暂无|不具备|^无$|^否$|还得租|需要租|打算买|得租",
            t,
        ):
            return False
        if re.search("有|自带|自备|备好|车在|有辆|有台|自个|已经买|骑着|已买|^是$|^能$|自己的", t):
            return True
    if i == 5:
        for pattern, result in [
            ("下[一个]*(?:周|星期|礼拜)|下週", "下周"),
            ("明天|明儿|明日|明早|明个|明晚|明[夭添]", "明天"),
            (
                "随时|随叫|现在|今天|马上|立刻|即刻|当[天日]|都行|随[时事]间|啥时候都|随[時便]|随叫随到",
                "随时",
            ),
            (
                "再看|再定|待定|不确定|还没|没.{0,4}定|未定|看情况|暂时不|再说|说不准|还不|没想|暂不|不一定|暂未|不好说|未确定",
                "待定",
            ),
        ]:
            if re.search(pattern, t):
                return result
    if i == 6:
        for pattern, result in [
            (
                "没有|没做|没送|没干|没跑|没接|没当|无经验|无配送|没啥|第一次|从未|新人|新手|小白|零经验|入门|不曾|没经验|未做|^无$|0年|没得|^没$|未干过|从来没",
                "无经验",
            ),
            ("半年|半个年|[6六]个?月", "半年"),
            ("(?<![0-9])[2二两俩]年|24个?月", "2年"),
            ("(?<![0-9])[1一壹]年|12个?月", "1年"),
        ]:
            if re.search(pattern, t):
                return result
    return None
