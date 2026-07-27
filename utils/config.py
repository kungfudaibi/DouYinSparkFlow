import json
import logging
import os
import sys
from enum import Enum

from utils import norm
from utils.logger import setup_logger

logger = setup_logger(level=logging.DEBUG)

DEBUG = True
config = None
userData = None


class Environment(Enum):
    GITHUBACTION = "GITHUB_ACTION"
    LOCAL = "LOCAL"
    PACKED = "PACKED"

    def __str__(self):
        return self.value


def get_environment():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Environment.PACKED
    if os.getenv("GITHUB_ACTIONS") == "true":
        return Environment.GITHUBACTION
    return Environment.LOCAL


def get_config():
    """读取服务端运行配置。"""
    global config
    if config:
        return config

    config = {
        "proxyAddress": os.getenv("PROXY_ADDRESS", ""),
        "messageTemplate": os.getenv(
            "MESSAGE_TEMPLATE",
            "[盖瑞]今日火花[加一]\\n—— [右边] 每日一言 [左边] ——\\n[API]",
        ),
        "hitokotoTypes": json.loads(
            os.getenv("HITOKOTO_TYPES", '["文学","影视","诗词","哲学"]')
        ),
        "matchMode": os.getenv("MATCH_MODE", "nickname"),
        "browserTimeout": int(os.getenv("BROWSER_TIMEOUT", "120000")),
        "friendListTimeout": int(os.getenv("FRIEND_LIST_WAIT_TIME", "2000")),
        "taskRetryTimes": int(os.getenv("TASK_RETRY_TIMES", "3")),
        "sendConfirmTimeout": int(os.getenv("SEND_CONFIRM_TIMEOUT", "15000")),
        "artifactsDir": os.getenv("ARTIFACTS_DIR", "artifacts"),
        "logLevel": os.getenv("LOG_LEVEL", "INFO"),
    }
    return config


def get_userData():
    """
    持久浏览器配置只对应一个抖音账号。登录态由浏览器用户目录保存，
    不再从环境变量注入 Cookie。
    """
    global userData
    if userData is not None:
        return userData

    try:
        tasks = json.loads(os.getenv("TASKS", "[]"))
    except json.JSONDecodeError as exc:
        raise ValueError("TASKS 不是合法 JSON") from exc

    if not isinstance(tasks, list) or len(tasks) != 1:
        raise ValueError("服务端持久浏览器模式要求 TASKS 中恰好配置一个账号")

    task = tasks[0]
    username = str(task.get("username", "")).strip() or "未知用户"
    unique_id = str(task.get("unique_id", "")).strip()
    targets = [
        norm(str(target))
        for target in task.get("targets", [])
        if str(target).strip()
    ]

    if not unique_id:
        raise ValueError(f"{username} 的任务缺少 unique_id")
    if not targets:
        raise ValueError(f"{username} 的任务没有有效 targets")

    userData = [
        {
            "unique_id": unique_id,
            "username": username,
            "targets": targets,
        }
    ]
    return userData
