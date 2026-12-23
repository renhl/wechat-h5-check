"""从已打开的微信「文件传输助手」采集 H5 截图。只支持中文 Android 界面。"""

import re
from pathlib import Path
from urllib.parse import urlsplit


class WeChatDevice:
    def __init__(self, udid: str, server: str):
        if not isinstance(udid, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", udid):
            raise RuntimeError("请指定一台 Android 设备的序列号")
        self.udid, self.server = udid, server

    def __enter__(self):
        try:
            from appium import webdriver
            from appium.options.android import UiAutomator2Options
            from selenium.webdriver.support.ui import WebDriverWait

            options = UiAutomator2Options()
            options.udid = self.udid
            options.no_reset = True
            options.skip_unlock = True
            options.set_capability("appium:autoLaunch", False)
            self.driver = webdriver.Remote(self.server, options=options)
            self.wait = WebDriverWait(self.driver, 15)
        except Exception as exc:
            raise RuntimeError("无法建立 Appium UiAutomator2 会话") from exc
        caps = self.driver.capabilities
        if caps.get("deviceUDID", caps.get("appium:deviceUDID")) != self.udid:
            self._close()
            raise RuntimeError("无法确认 Appium 连接的是指定设备")
        return self

    def _close(self):
        try:
            self.driver.quit()
        except Exception as exc:
            raise RuntimeError("无法关闭 Appium 会话") from exc

    def __exit__(self, *args):
        self._close()

    def _one(self, condition):
        nodes = self.driver.find_elements(
            "xpath", f"//*[@package='com.tencent.mm' and @displayed='true' and ({condition})]"
        )
        return nodes[0] if len(nodes) == 1 else None

    def _composer(self):
        if self.driver.current_package != "com.tencent.mm":
            return None
        if not self.driver.current_activity.endswith((".ui.LauncherUI", ".ui.chatting.ChattingUI")):
            return None
        # 返回控件和标题须同属不包含输入框的标题栏，排除消息正文里的同名文本。
        title = self._one(
            "@text='文件传输助手' and ancestor::*[.//*[@content-desc='返回'] "
            "and not(.//android.widget.EditText)]"
        )
        if title:
            return self._one("@class='android.widget.EditText' and @enabled='true'")

    def _webview(self):
        if self.driver.current_package != "com.tencent.mm":
            return None
        if "webview" not in self.driver.current_activity.lower():
            return None
        return self._one(
            "contains(@class,'WebView') and .//*[@displayed='true' and "
            "(string-length(@text)>0 or string-length(@content-desc)>0)]"
        )

    def capture(self, url: str, target: Path) -> None:
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
                raise RuntimeError("仅接受不含登录信息的 HTTP(S) 链接")
            if re.search(r'[\s\x00-\x1f\x7f"\ue000-\uf8ff]', url):
                raise RuntimeError("请先对链接中的特殊字符做 URL 编码")

            box = self._composer()
            if not box or box.get_attribute("text") != "":
                raise RuntimeError("请打开微信文件传输助手，确认输入框为空")
            box.send_keys(url)
            send = self.wait.until(lambda _: self._one(
                "@class='android.widget.Button' and @clickable='true' and @enabled='true' "
                "and (@text='发送' or @content-desc='发送')"
            ))
            box = self._composer()
            if not box or box.get_attribute("text") != url:
                raise RuntimeError("会话或输入内容不匹配，未点击发送")
            send.click()

            def sent_link(_):
                box = self._composer()
                if box and box.get_attribute("text") == "":
                    links = self.driver.find_elements(
                        "xpath", '(//android.widget.TextView[@package="com.tencent.mm" '
                        f'and @displayed="true" and @text="{url}"])[last()]'
                    )
                    if links and links[0].get_attribute("text") == url:
                        return links[0]

            self.wait.until(sent_link).click()
            self.wait.until(lambda _: self._webview())
            image = self.driver.get_screenshot_as_png()
            if not self._webview() or not image.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("无法确认截图属于已打开的微信网页")
            self.driver.back()
            self.wait.until(lambda _: self._composer())
            target.write_bytes(image)
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError("未取得可核实的微信网页截图，请检查设备和页面状态") from exc
