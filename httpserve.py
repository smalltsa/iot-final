"""兩個本機伺服器（假 IoTtalk、控制台）共用的啟動方式：同時聽 IPv4 和 IPv6。

平常用法不變（http://127.0.0.1:8000/ 或區網 IP 照樣連得到）。IPv6 不能用的機器會自動退回只聽 IPv4。
多聽 IPv6 的原因：宿舍桌機上 127.0.0.1 的連線會被隨機斷掉（很可能是那台的網路過濾軟體），
但 [::1] 不會，所以那台跑測試時改用 IOT_TEST_HOST=[::1]。
"""
import socket
from http.server import ThreadingHTTPServer


class _DualStackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)   # 0 = IPv4 也收
        super().server_bind()


def make_server(port, handler):
    try:
        return _DualStackServer(("::", port), handler)
    except OSError:
        return ThreadingHTTPServer(("0.0.0.0", port), handler)
