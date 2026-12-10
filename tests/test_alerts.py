from qt.alerts import Alerter, gap_alerts
from qt.arb import Pair
from qt.models import TopOfBook


class FakeHTTP:
    def __init__(self):
        self.posts = []

    def post(self, url, data=None, timeout=None, headers=None):
        self.posts.append((url, data, headers))


def test_gap_alert_once_per_half_hour(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("NTFY_TOPIC=qt-test-topic\n")
    http, logs = FakeHTTP(), []
    a = Alerter(log=logs.append, send_mac=False, http=http)
    p = Pair("g", "K", "p", "grp", title="Iowa St. vs Iowa (Dec 10)")
    books = {"K": TopOfBook("kalshi", "K", 0.53, 0.55, 1, 1),
             "p": TopOfBook("polymarket_us", "p", 0.47, 0.49, 1, 1)}
    assert gap_alerts(a, [p], books, gap=0.04, now=1000) == 1
    assert gap_alerts(a, [p], books, gap=0.04, now=1100) == 0      # throttled
    assert gap_alerts(a, [p], books, gap=0.04, now=1000 + 1801) == 1
    url, body, headers = http.posts[0]
    assert url == "https://ntfy.sh/qt-test-topic"
    assert "Iowa St. to win is 54c on Kalshi vs 48c on Polymarket" in body.decode()
    assert headers["Click"] == "https://predictions.draftkings.com"


def test_no_alert_when_prices_agree(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = Alerter(log=lambda m: None, send_mac=False, http=FakeHTTP())
    p = Pair("g", "K", "p", "grp")
    books = {"K": TopOfBook("kalshi", "K", 0.50, 0.52, 1, 1),
             "p": TopOfBook("polymarket_us", "p", 0.49, 0.51, 1, 1)}
    assert gap_alerts(a, [p], books, gap=0.04, now=1) == 0
