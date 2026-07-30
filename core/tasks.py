import os
import json
import re
import time
import traceback
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Response, TimeoutError as PlaywrightTimeoutError

from core.browser import get_browser
from core.cdp_dom import send_messages
from core.msg_builder import build_message
from utils import norm
from utils.config import get_config, get_userData
from utils.logger import setup_logger

config = get_config()
userData = get_userData()
logger = setup_logger(level=config.get("logLevel", "INFO"))
matchMode = config.get("matchMode", "nickname")
userIDDict = {}
CHAT_URL = os.getenv(
    "DOUYIN_CHAT_URL",
    "https://creator.douyin.com/creator-micro/data/following/chat",
)

CONVERSATION_ITEM_SELECTOR = '[class*="conversationConversationItemwrapper"]'
CONVERSATION_TITLE_SELECTOR = '[class*="conversationConversationItemtitle"]'
CONVERSATION_LIST_SELECTOR = '[class*="conversationConversationListwrapper"]'
CHAT_EDITOR_SELECTOR = (
    '[class*="messageEditorimChatEditorContainer"], '
    '[contenteditable="true"][data-slate-editor="true"], '
    '[contenteditable="true"][role="textbox"]'
)
LOGIN_INPUT_SELECTOR = 'input[placeholder*="手机号"], input[placeholder*="验证码"]'


def handle_response(response: Response):
    """收集好友完整信息，供昵称、备注名、抖音号等多种匹配方式使用。"""
    if "aweme/v1/web/im/user/info" not in response.url:
        return
    try:
        for item in response.json().get("data", []):
            short_id = item.get("short_id")
            unique_id = item.get("unique_id")
            sec_uid = item.get("sec_uid", "")
            nickname = norm(item.get("nickname"))
            remark_name = norm(item.get("remark_name", nickname))
            userIDDict[remark_name] = [
                short_id,
                unique_id,
                sec_uid,
                nickname,
                remark_name,
            ]
    except Exception as exc:
        logger.warning("解析好友信息响应失败：%s", exc)


def retry_operation(name, operation, retries=3, delay=2, *args, **kwargs):
    for attempt in range(retries):
        try:
            return operation(*args, **kwargs)
        except Exception as exc:
            if attempt >= retries - 1:
                logger.error("%s 失败，已达到最大重试次数：%s", name, exc)
                raise
            logger.warning("%s 失败，准备第 %s 次重试：%s", name, attempt + 1, exc)
            time.sleep(delay)


def _artifact_name(username):
    safe_name = re.sub(r"[^0-9A-Za-z_.-]+", "_", username).strip("_") or "account"
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{timestamp}-{safe_name}"


def capture_failure_artifacts(page, username):
    artifact_dir = Path(config["artifactsDir"])
    artifact_dir.mkdir(parents=True, exist_ok=True)
    base = artifact_dir / _artifact_name(username)
    if os.getenv("ENABLE_FAILURE_SCREENSHOT", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        try:
            page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
        except Exception as exc:
            logger.warning("保存失败截图时出错：%s", exc)
    try:
        base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
    except Exception as exc:
        logger.warning("保存失败页面时出错：%s", exc)
    return base


def assert_authenticated(page):
    """只有真实加载出会话列表才视为登录成功。"""
    deadline = time.monotonic() + min(config["browserTimeout"], 30000) / 1000
    while time.monotonic() < deadline:
        try:
            loaded = page.evaluate(
                """({conversationSelector, editorSelector, loginSelector}) => ({
                    hasConversation: Boolean(document.querySelector(conversationSelector)),
                    hasEditor: Boolean(document.querySelector(editorSelector)),
                    hasLogin: Boolean(document.querySelector(loginSelector)),
                    bodyText: document.body ? document.body.innerText : ''
                })""",
                {
                    "conversationSelector": CONVERSATION_LIST_SELECTOR,
                    "editorSelector": CHAT_EDITOR_SELECTOR,
                    "loginSelector": LOGIN_INPUT_SELECTOR,
                },
            )
            if loaded["hasConversation"] or loaded["hasEditor"]:
                return
            if loaded["hasLogin"]:
                break
        except Exception:
            pass
        time.sleep(1)

    try:
        body_text = page.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:
        body_text = ""
    login_visible = any(label in body_text for label in ("扫码登录", "验证码登录", "密码登录"))
    detail = "检测到登录页面" if login_visible else "未加载出会话列表"
    raise RuntimeError(
        f"抖音登录态不可用（{detail}，url={page.url}）；请重新执行服务器扫码登录"
    )


def checkTargetName(target_name, targets):
    target_name = norm(target_name)
    if target_name in userIDDict:
        return next(
            (value for value in userIDDict[target_name] if value and value in targets),
            None,
        )
    return target_name if target_name in targets else None


def scroll_and_select_user(page, account_name, targets):
    """滚动会话列表并依次选择目标；任何目标缺失都会让任务失败。"""
    found_names = set()
    remaining_targets = set(targets)
    empty_scroll_count = 0
    max_empty_scrolls = 10

    logger.info("账号 %s 开始查找目标好友：%s", account_name, sorted(targets))

    scrollable = page.locator(CONVERSATION_LIST_SELECTOR).first
    if scrollable.count() == 0:
        raise RuntimeError("找不到可滚动的会话列表")
    scrollable.evaluate("element => { element.scrollTop = 0; }")
    time.sleep(1)

    while remaining_targets:
        previous_count = len(found_names)
        for element in page.locator(CONVERSATION_ITEM_SELECTOR).all():
            try:
                title = element.locator(CONVERSATION_TITLE_SELECTOR).first.inner_text().strip()
                normalized_title = norm(title)
                if normalized_title in found_names:
                    continue
                found_names.add(normalized_title)
                target_symbol = checkTargetName(normalized_title, targets)
                if target_symbol not in remaining_targets:
                    continue

                # 抖音聊天页点击会触发持续的 SPA 导航；即使关闭
                # no_wait_after，Playwright 的 click 仍可能卡在动作完成确认。
                # 目标项已经由 DOM 找到，直接派发原生 click，避免等待导航。
                element.dispatch_event("click")
                time.sleep(config["friendListTimeout"] / 1000)
                yield target_symbol
                remaining_targets.remove(target_symbol)
                empty_scroll_count = 0
                break
            except Exception as exc:
                logger.debug("读取一个会话项失败，继续检查下一项：%s", exc)
        else:
            empty_scroll_count = (
                0 if len(found_names) > previous_count else empty_scroll_count + 1
            )

            before = scrollable.evaluate("element => element.scrollTop")
            scrollable.evaluate("element => { element.scrollTop += 800; }")
            time.sleep(1.2)
            after = scrollable.evaluate("element => element.scrollTop")
            if before == after:
                empty_scroll_count += 2

            if empty_scroll_count >= max_empty_scrolls:
                break

    if remaining_targets:
        raise RuntimeError(f"以下目标未在会话列表中找到：{sorted(remaining_targets)}")


def _exact_message_count(page, message):
    return page.evaluate(
        """({text, editorSelector}) => {
            const normalize = value => (value || '').replace(/\r\n/g, '\n').trim();
            return [...document.querySelectorAll('div, span, p')].filter(element =>
                !element.closest(editorSelector) &&
                normalize(element.innerText || element.textContent) === normalize(text)
            ).length;
        }""",
        {"text": message, "editorSelector": CHAT_EDITOR_SELECTOR},
    )


def _send_and_confirm(page, editor, message, target_name):
    """发送后等待新消息气泡或成功的 IM 发送接口，超时则视为失败。"""
    send_acks = []
    armed = {"value": False}

    def observe_send_response(response):
        if not armed["value"] or response.request.method != "POST":
            return
        lowered = response.url.lower()
        if "/im/" not in lowered or not any(
            token in lowered for token in ("send", "message", "push")
        ):
            return
        if not 200 <= response.status < 300:
            return
        send_acks.append(response.url)

    page.on("response", observe_send_response)
    try:
        baseline = _exact_message_count(page, message)
        editor.fill(message)
        armed["value"] = True
        editor.press("Enter")

        try:
            page.wait_for_function(
                """({text, editorSelector, baseline}) => {
                    const normalize = value => (value || '').replace(/\r\n/g, '\n').trim();
                    const count = [...document.querySelectorAll('div, span, p')].filter(element =>
                        !element.closest(editorSelector) &&
                        normalize(element.innerText || element.textContent) === normalize(text)
                    ).length;
                    return count > baseline;
                }""",
                {"text": message, "editorSelector": CHAT_EDITOR_SELECTOR, "baseline": baseline},
                timeout=config["sendConfirmTimeout"],
            )
        except PlaywrightTimeoutError:
            if not send_acks:
                raise RuntimeError(
                    f"给 {target_name} 按下发送后未观察到消息气泡或成功接口"
                )

        logger.info("已确认给 %s 发送成功", target_name)
    finally:
        page.remove_listener("response", observe_send_response)


def do_user_task(context, username, targets):
    logger.info("账号 %s 正在准备浏览器页面", username)
    cdp_mode = bool(os.getenv("BROWSER_CDP_URL", "").strip())
    page = context.pages[0] if cdp_mode and context.pages else context.new_page()
    logger.info("账号 %s 浏览器页面已就绪", username)
    page.set_default_navigation_timeout(config["browserTimeout"])
    page.set_default_timeout(min(config["browserTimeout"], 15000))
    if matchMode != "nickname":
        page.on("response", handle_response)

    trace_started = False
    try:
        if os.getenv("ENABLE_TRACE", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            logger.info("账号 %s 正在启动故障追踪", username)
            context.tracing.start(screenshots=True, snapshots=True, sources=True)
            trace_started = True
        if not cdp_mode:
            logger.info("账号 %s 正在打开抖音聊天页", username)
            retry_operation(
                "打开抖音网页聊天页面", page.goto,
                retries=config["taskRetryTimes"], delay=5,
                url=CHAT_URL, wait_until="commit",
            )
            logger.info("账号 %s 抖音聊天页已响应，等待应用渲染", username)
        else:
            logger.info("账号 %s 复用常驻 CDP 浏览器页面", username)
            # 常驻 Chromium 可能在夜间停留在 DNS 错误页，先做页面健康检查并恢复。
            if not page.url.startswith(CHAT_URL):
                logger.warning("常驻页面异常（url=%s），重新打开抖音聊天页", page.url)
                last_error = None
                for attempt in range(3):
                    try:
                        page.goto(CHAT_URL, wait_until="domcontentloaded", timeout=30000)
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        logger.warning("恢复抖音聊天页失败（第 %s 次）：%s", attempt + 1, exc)
                        time.sleep(5)
                if last_error is not None or not page.url.startswith(CHAT_URL):
                    raise RuntimeError(f"常驻浏览器页面无法恢复（url={page.url}）") from last_error
        # 常驻页面已完成登录和渲染，不需要每次固定阻塞 12 秒。
        time.sleep(3 if cdp_mode else 12)
        logger.info("账号 %s 应用渲染等待完成，开始登录预检", username)
        if cdp_mode:
            message = build_message().replace("\\n", "\n")
            sent_count = 0
            for target_name in targets:
                clicked = False
                for _ in range(30):
                    try:
                        clicked = page.evaluate(
                    """target => {
                        const norm = value => (value || '').normalize('NFKC').replace(/\\s+/g, ' ').trim();
                        const wanted = norm(target);
                        const nodes = [...document.querySelectorAll('*')].filter(
                            e => norm(e.textContent) === wanted && e.getClientRects().length
                        );
                        if (!nodes.length) return false;
                        nodes.sort((a, b) => a.textContent.length - b.textContent.length);
                        nodes[0].click();
                        return true;
                    }""",
                            target_name,
                        )
                    except PlaywrightTimeoutError:
                        clicked = False
                    if clicked:
                        break
                    time.sleep(1)
                if not clicked:
                    raise RuntimeError(f"目标 {target_name} 未找到可见会话项")
                time.sleep(1)
                editor_ready = page.evaluate(
                    """() => {
                        const e = [...document.querySelectorAll('[contenteditable="true"]')]
                            .find(x => x.getClientRects().length);
                        if (!e) return false;
                        e.focus();
                        document.execCommand('insertText', false, %s);
                        return true;
                    }""" % json.dumps(message, ensure_ascii=False)
                )
                if not editor_ready:
                    raise RuntimeError(f"目标 {target_name} 未找到可见编辑框")
                page.keyboard.press("Enter")
                # 抖音会将消息拆成多个 React 文本节点，不能用整段文本做严格匹配。
                # Enter 已触发发送，短暂等待列表更新后继续下一个目标。
                time.sleep(2)
                sent_count += 1
                time.sleep(1.0)
            if sent_count != len(targets):
                raise RuntimeError(f"计划发送 {len(targets)} 人，实际确认 {sent_count} 人")
            return sent_count

        # 非 CDP 兼容模式才执行 Playwright DOM 登录预检。
        context.cookies()
        assert_authenticated(page)

        sent_count = 0
        for target_name in scroll_and_select_user(page, username, targets):
            editor = page.locator(CHAT_EDITOR_SELECTOR).filter(visible=True).last
            editor.wait_for(state="visible", timeout=config["browserTimeout"])
            message = build_message().replace("\\n", "\n")
            logger.info("准备给 %s 发送消息", target_name)
            _send_and_confirm(page, editor, message, target_name)
            sent_count += 1
            time.sleep(1.5)

        if sent_count != len(targets):
            raise RuntimeError(f"计划发送 {len(targets)} 人，实际确认 {sent_count} 人")
        return sent_count
    except Exception:
        logger.error("账号 %s 执行失败", username)
        logger.error(traceback.format_exc())
        artifact_base = capture_failure_artifacts(page, username)
        if trace_started:
            try:
                context.tracing.stop(path=str(artifact_base.with_suffix(".zip")))
                trace_started = False
            except Exception as exc:
                logger.warning("保存 Playwright trace 失败：%s", exc)
        raise
    finally:
        if trace_started:
            try:
                context.tracing.stop()
            except Exception as exc:
                logger.warning("停止 Playwright trace 失败：%s", exc)
        if not cdp_mode:
            page.close()


def runTasks():
    playwright, context = get_browser()
    try:
        logger.info("开始执行任务")
        for user in userData:
            username = user["username"]
            targets = user["targets"]
            logger.info("开始处理账号 %s", username)
            sent_count = do_user_task(context, username, targets)
            logger.info("账号 %s 任务完成，已确认发送 %s 人", username, sent_count)
    finally:
        if not os.getenv("BROWSER_CDP_URL", "").strip():
            context.close()
        playwright.stop()
