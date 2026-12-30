"""Serve the local conversation client without remote assets or embedded credentials."""
from pathlib import Path

from fastapi.responses import FileResponse, RedirectResponse
from .demo import QUESTIONS

WEB = Path(__file__).with_name("web")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; "
                               "form-action 'none'; base-uri 'none'",
    "Cache-Control":"no-store",
    "X-Content-Type-Options":"nosniff",
    "Referrer-Policy":"no-referrer",
}


def attach(app):
    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/chat")

    @app.get("/chat", include_in_schema=False)
    def chat():
        return FileResponse(WEB/"index.html", headers=HEADERS)

    @app.get("/chat/style.css", include_in_schema=False)
    def style():
        return FileResponse(WEB/"style.css", headers=HEADERS, media_type="text/css")

    @app.get("/chat/main.js", include_in_schema=False)
    def script():
        return FileResponse(WEB/"main.js", headers=HEADERS, media_type="text/javascript")

    @app.get("/chat/examples", summary="多轮起始问题")
    def starters():
        return [dict(title="事件报告", message="境内运输机场的维修单位发现一架航空器疑似受到外来物损伤。"
                     "现有信息能确定必须在 12 小时内向监管局提交报告表吗？"),
            dict(title="演练责任",message=QUESTIONS["actor"]["question"]),
            dict(title="Agent 查证",message=QUESTIONS["agent"]["question"]),
            dict(title="跨文件追溯",suggested=True,message="《公共航空危险品运输地面服务代理人备案管理办法》第十四条追溯两跳，关注备案材料"),
            dict(title="款项限定",message="从《民用机场和民用航空器内禁止吸烟的规定》第十二条追溯三跳。"),
            dict(title="旅客服务",suggested=True,message=QUESTIONS["logic"]["question"]),
            dict(title="调查配合",message=QUESTIONS["gap"]["question"])]
