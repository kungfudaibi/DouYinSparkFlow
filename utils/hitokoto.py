import requests
import logging
from utils.config import get_config

hitokotoApi = "https://v1.hitokoto.cn/"
logger = logging.getLogger(__name__)

allHitokotoTypes = {
    "动画": "a",
    "漫画": "b",
    "游戏": "c",
    "文学": "d",
    "原创": "e",
    "来自网络": "f",
    "其他": "g",
    "影视": "h",
    "诗词": "i",
    "哲学": "k",
    "抖机灵": "l",
}


def request_hitokoto():
    """请求一言 API 获取一句话"""
    config = get_config()
    
    api_url = hitokotoApi

    for t in allHitokotoTypes.keys():
        if t in config["hitokotoTypes"]:
            if "?" not in api_url:
                api_url += "?"
            if "c=" in api_url:
                api_url += f"&c={allHitokotoTypes[t]}"
            else:
                api_url += f"c={allHitokotoTypes[t]}"

    try:
        response = requests.get(api_url, timeout=8)
        response.raise_for_status()
        data = response.json()
        quote = str(data.get("hitokoto", "")).strip()
        if not quote:
            raise ValueError("一言 API 返回空内容")
        theFrom = data.get("from")
        if theFrom is None or theFrom.strip() == "":
            theFrom = "未知来源"
        theFromWho = data.get("from_who")
        if theFromWho is None or theFromWho.strip() == "":
            theFromWho = "未知作者"
        return f"{quote} —— {theFrom} ({theFromWho})"
    except Exception as exc:
        logger.warning("一言 API 请求失败，使用本地兜底文案: %s", exc)
        return "今天也要保持联系，愿你一切顺利。 —— 本地兜底"
