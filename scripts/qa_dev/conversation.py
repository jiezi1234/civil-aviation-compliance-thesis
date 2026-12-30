"""Local conversational turns. A salutation can never stand in for a substantive question."""
import re
import unicodedata

from . import decision, references

# Only entire expressions qualify. In particular, neither an affirmative answer
# nor a number is small talk: they can resolve a condition in an active turn.
HELLO = (r"你好(?:呀|啊|哇|哦|鸭|嘞)?|您好(?:呀|啊)?|哈[喽啰罗咯囉]|嗨(?:嗨)?|嘿|"
         r"早上好|上午好|中午好|下午好|晚上好|早安|午安|"
         r"hi there|hello there|hi+|hello+|hey+|good (?:morning|afternoon|evening)|👋[🏻-🏿]?")
PRESENCE = r"(?:你|您|有人)?在(?:线)?(?:吗|嘛|么|不在)|有人(?:吗|嘛|么)|在不|能收到吗|能看见吗|are you there"
THANKS = (r"谢谢(?:你|您)?(?:了|啦|呀|哦|哈)?|多谢(?:了|啦)?|感谢(?:你|您)?|辛苦了|"
          r"谢啦|(?:谢谢|感谢)(?:你的|您的)帮助|thanks(?: a lot)?|thank you(?: very much)?|thx|🙏[🏻-🏿]?")
BYE = r"再见(?:了|啦)?|回头见|拜拜|晚安|下次见|bye(?: bye)?|goodbye|see you"
HELP = (
    r"请问(?:一下)?|(?:我)?想(?:问|咨询|请教)(?:一下|个问题|一个问题)|我有(?:一)?个问题|"
    r"(?:可以|能)问(?:你)?(?:一)?个问题吗|(?:你|您)?(?:可以|能)帮我(?:查一下)?吗|"
    r"(?:你|您)(?:是谁|叫什么(?:名字)?|是做什么的|是干(?:什么|啥)的|是什么助手|有什么用|"
    r"(?:可以|能|能够)(?:帮我)?(?:做|干|查|查询|回答|解决|提供)(?:些|点)?(?:什么|哪些|啥)(?:问题|内容|服务)?|"
    r"能帮我(?:什么|什么忙)|能干嘛)|"
    r"(?:你|您)?(?:有|支持|能做)(?:什么|哪些)功能|你的功能是什么|"
    r"(?:我)?(?:可以|能)(?:问你|问|查)(?:些)?什么(?:问题)?|"
    r"(?:(?:你|您)?(?:能|可以)|请)?(?:介绍(?:一下|下)?(?:你自己|自己|你的功能)|自我介绍(?:一下)?)(?:吗)?|"
    r"(?:我该|我应该)?(?:怎么用(?:你|这个助手)?|如何使用(?:你|这个助手)?|怎么提问|如何提问)|"
    r"使用说明|帮助|功能介绍|提问示例|/?help|who are you|what can you do|can you help me|"
    r"how (?:do i|can i) use (?:you|this)"
)
INTENTS = [(name,re.compile(pattern)) for name,pattern in (
    ("greeting",HELLO+"|早|你好吗|how are you"),("presence",PRESENCE),("thanks",THANKS),("farewell",BYE),("help",HELP))]
SEPARATORS = " \t\r\n,，。.!！?？~～、；;:：\ufe0f"
# Remove a polite opening only at a clear boundary. Match the original string
# so that titles, clause numbers, punctuation and quoted facts stay untouched.
OPENING = re.compile(rf"(?:{HELLO}|{PRESENCE}|{THANKS})(?:[{re.escape(SEPARATORS)}]+|"
                     r"(?=请问|我想|帮我|《|你好|您好|你能|你是|你可以|👋))",re.I)
CLOSING = re.compile(rf"(?P<sep>[,，。!！?？\s]+)(?:{THANKS})[{re.escape(SEPARATORS)}]*$",re.I)


def classify(text):
    clean = unicodedata.normalize("NFKC",text).casefold().strip(SEPARATORS)
    clean = " ".join(clean.split())
    if clean.startswith("请问") and clean not in {"请问","请问一下"}:
        clean = clean[2:].lstrip(SEPARATORS)
    for name,pattern in INTENTS:
        if pattern.fullmatch(clean) or (clean.endswith(("啊","呢","呀","啦")) and pattern.fullmatch(clean[:-1])):
            return name
    return None


def interpret(message):
    """Return a local intent or the unchanged business payload after any clear salutation."""
    body = message.strip()
    # Accept "你是谁？你能做什么？" only when *all* parts are social.
    # Never let a recognized first clause hide another question.
    parts = [part for part in re.split(r"[,，。!！?？;；\n]+",body) if part.strip()]
    if len(parts)>1:
        intents = [classify(part) for part in parts]
        if all(intents):
            if intents[-1]=="thanks" and "help" in intents:
                return "help",body
            return intents[-1],body
    while body:
        if kind := classify(body):
            return kind,body
        if re.match(r"hi\s+[0-9]",body,re.I):  # May be a flight designator.
            break
        opening = OPENING.match(body)
        if not opening or opening.end()==len(body):
            break
        body = body[opening.end():]
    if ending := CLOSING.search(body):
        # Retain a question mark. It may distinguish a question from a fact.
        body = body[:ending.start()].rstrip()+"".join(ch for ch in ending["sep"] if ch in "?？")
    return classify(body),body


def reply(kind,context=None):
    context = context or {}
    if kind=="help":
        text = ("我是民航合规问答助手。可以帮你查法规原文、核对责任和时限，"
                "也可以沿条文引用追溯 1 到 3 跳。\n"
                "你可以直接描述遇到的情况，或输入《文件名》和条号。查到依据后，点引用编号就能看原文。")
    elif kind=="thanks":
        text = "不客气！"
    elif kind=="farewell":
        text = "再见！下次有民航法规方面的问题，随时来问。"
    else:
        greeting = "我在！" if kind=="presence" else "你好！"
        if context.get("retry_turn") or context.get("retry_query"):
            text = greeting+"刚才的查证还没完成。可以重试上一题，也可以问新问题。"
        elif context.get("clarification") or context.get("pending"):
            text = greeting+"可以继续补充刚才的问题，也可以直接问新问题。"
        elif context.get("refs") and context.get("topic")=="cross":
            text = greeting+"可以接着核对刚才的路径，也可以问新问题。"
        elif context.get("refs"):
            text = greeting+"我们可以接着刚才的条文聊，也可以换个问题。"
        else:
            text = greeting+"你想了解哪方面的民航规定？直接描述情况就行，我会帮你找对应的条文。"
    return decision.annotate(references.result(
        "conversation",text,model_mode="local",action="conversation",
        route="conversation",intent="conversation"),reason=kind)
