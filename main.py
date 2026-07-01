import os
import re
import sys
import time

from PyQt6.QtCore import QTimer, QUrl, pyqtSignal, Qt, QStandardPaths
from PyQt6.QtGui import QDesktopServices, QIcon, QPixmap
from PyQt6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineScript,
)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QFrame,
)

from auth import LoginOverlay, import_cookies


def get_resource_path(relative_path: str) -> str:
    """Get absolute path to resource, works for dev and for PyInstaller."""
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


def get_app_icon() -> QIcon:
    """Get theme-aware application icon with local fallback to SVG and PNG."""
    default_icon = QIcon(get_resource_path("hicolor/icon_comms.svg"))
    if default_icon.isNull():
        default_icon = QIcon(get_resource_path("hicolor/icon.png"))
    return QIcon.fromTheme("anti-comms", default_icon)


# Firefox UA to match the browser where cookies are generated.
# This prevents Google's servers from flagging a User-Agent mismatch on session cookies.
FIREFOX_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0"
)

_windows: list[QMainWindow] = []
_profile: QWebEngineProfile | None = None


def inject_unread_script(profile: QWebEngineProfile) -> None:
    """Inject a user script to count unreads and update page title in Google Chat."""
    script = QWebEngineScript()
    script.setName("google-chat-unread-monitor")
    script.setSourceCode("""
        (function() {
            if (window.location.hostname !== 'chat.google.com') return;

            function getUnreadCount() {
                var unreadElements = document.querySelectorAll('[aria-label*="unread" i], [aria-label*="new message" i]');
                var totalCount = 0;
                var hasUnread = false;
                
                unreadElements.forEach(function(el) {
                    hasUnread = true;
                    var label = el.getAttribute('aria-label') || '';
                    var match = label.match(/(\\d+)\\s+(?:unread|new)/i);
                    if (match) {
                        totalCount += parseInt(match[1], 10);
                    } else {
                        totalCount += 1;
                    }
                });
                
                return { count: totalCount, hasUnread: hasUnread };
            }
            
            function updateUnreadTitle() {
                if (window.location.hostname !== 'chat.google.com') return;
                var result = getUnreadCount();
                var currentTitle = document.title || "Google Chat";
                
                // Strip existing unread indicators from the start of the title
                var baseTitle = currentTitle.replace(/^\\(\\d+\\)\\s*/, '').replace(/^•\\s*/, '');
                var newTitle = baseTitle;
                
                if (result.count > 0) {
                    newTitle = "(" + result.count + ") " + baseTitle;
                } else if (result.hasUnread) {
                    newTitle = "• " + baseTitle;
                }
                
                if (document.title !== newTitle) {
                    document.title = newTitle;
                }
            }
            
            // Run initially and then every 2 seconds
            setTimeout(updateUnreadTitle, 1000);
            setInterval(updateUnreadTitle, 2000);
        })();
    """)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
    script.setRunsOnSubFrames(False)
    profile.scripts().insert(script)


def get_profile() -> QWebEngineProfile:
    """Return the shared, persistent WebEngine profile for both Chat and Messages."""
    global _profile
    if _profile is not None:
        return _profile

    _profile = QWebEngineProfile("AntiCommsProfile")

    # Shared persistent storage so both applications remain signed in together.
    local_data_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    storage = os.path.join(local_data_dir, "webengine")
    _profile.setPersistentStoragePath(storage)
    _profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies
    )
    _profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)

    _profile.setHttpUserAgent(FIREFOX_USER_AGENT)
    _profile.setHttpAcceptLanguage("en-US,en;q=0.9")

    s = _profile.settings()
    s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.FocusOnNavigationEnabled, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, False)

    inject_unread_script(_profile)

    return _profile


# ── Custom Page and View Subclasses ──────────────────────────────────────

class CustomWebEnginePage(QWebEnginePage):
    """Custom page that intercepts Google sign-in navigations and
    delegates non-Google link clicks to the system browser."""

    login_required = pyqtSignal(QUrl)

    def acceptNavigationRequest(self, url, _type, isMainFrame):
        host = url.host().lower()

        # Intercept Google sign-in (main frame only)
        if isMainFrame and host in (
            "accounts.google.com",
            "accounts.youtube.com",
        ):
            self.login_required.emit(url)
            return False

        # Open non-Google links in the default browser
        if _type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            allowed = (
                "google.com",
                "google.co.uk",
                "gstatic.com",
                "googleusercontent.com",
                "googleapis.com",
            )
            if host and not any(host.endswith(h) for h in allowed):
                QDesktopServices.openUrl(url)
                return False

        return super().acceptNavigationRequest(url, _type, isMainFrame)


class CustomWebEngineView(QWebEngineView):
    """Handles pop-ups by opening popup windows that share the profile."""

    def createWindow(self, _type):
        win = PopupWindow()
        _windows.append(win)
        win.show()
        return win.browser


class PopupWindow(QMainWindow):
    """Popup window for popup clicks, sharing the main session profile."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("anti-comms | Loading...")
        self.resize(600, 700)

        self.setWindowIcon(get_app_icon())

        self.browser = QWebEngineView()
        page = CustomWebEnginePage(get_profile(), self.browser)
        self.browser.setPage(page)
        self.setCentralWidget(self.browser)

        self.browser.titleChanged.connect(self._on_title_changed)
        page.windowCloseRequested.connect(self.close)

    def _on_title_changed(self, title: str) -> None:
        if title:
            self.setWindowTitle(f"anti-comms | {title}")
        else:
            self.setWindowTitle("anti-comms")

    def closeEvent(self, event) -> None:
        if self in _windows:
            _windows.remove(self)
        super().closeEvent(event)


# ── Premium Tab Button Widget ───────────────────────────────────────────

class TabBarButton(QFrame):
    """Custom premium minimalist tab button with icon, label, and unread activity badge."""

    clicked = pyqtSignal(int)

    def __init__(self, index: int, label_text: str, icon_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.index = index
        self.is_active = False

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("TabBarButton")

        # Layout
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)

        # Icon Label
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(18, 18)
        self.icon_label.setScaledContents(True)
        if os.path.exists(icon_path):
            self.icon_label.setPixmap(QPixmap(icon_path))
        layout.addWidget(self.icon_label)

        # Text Label
        self.text_label = QLabel(label_text)
        self.text_label.setObjectName("TabText")
        layout.addWidget(self.text_label)

        # Activity Badge Label
        self.badge_label = QLabel()
        self.badge_label.setObjectName("TabBadge")
        self.badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_label.hide()
        layout.addWidget(self.badge_label)

        # Bottom Indicator Line
        self.indicator_line = QFrame(self)
        self.indicator_line.setFixedHeight(2)
        self.indicator_line.setObjectName("TabIndicator")
        self.indicator_line.hide()

        self.update_style()

    def set_active(self, active: bool) -> None:
        """Set active selection state and redraw style."""
        self.is_active = active
        self.indicator_line.setVisible(active)
        self.update_style()

    def set_activity(self, count: int, has_dot: bool) -> None:
        """Display an activity badge (unread count or dot) on the tab."""

        if count > 0:
            self.badge_label.setText(str(count))
            self.badge_label.setToolTip(f"{count} unread notifications")
            # Apply count badge styling
            self.badge_label.setStyleSheet(
                "QLabel#TabBadge {"
                "  background-color: #ef4444;"
                "  color: #ffffff;"
                "  border-radius: 7px;"
                "  padding: 0px 5px;"
                "  font-size: 10px;"
                "  font-weight: 800;"
                "  min-width: 14px;"
                "  min-height: 14px;"
                "}"
            )
            self.badge_label.show()
        elif has_dot:
            self.badge_label.setText("")
            self.badge_label.setToolTip("New activity")
            # Apply generic dot styling
            self.badge_label.setStyleSheet(
                "QLabel#TabBadge {"
                "  background-color: #ef4444;"
                "  border-radius: 4px;"
                "  min-width: 8px;"
                "  max-width: 8px;"
                "  min-height: 8px;"
                "  max-height: 8px;"
                "}"
            )
            self.badge_label.show()
        else:
            self.badge_label.hide()

    def clear_activity(self) -> None:
        """Hide activity indicators."""
        self.badge_label.hide()

    def update_style(self) -> None:
        """Apply style rules dynamically based on states."""
        if self.is_active:
            self.setStyleSheet(
                "QFrame#TabBarButton {"
                "  background-color: rgba(255, 255, 255, 0.08);"
                "  border: 1px solid rgba(255, 255, 255, 0.12);"
                "  border-radius: 8px;"
                "}"
                "QLabel {"
                "  background-color: transparent;"
                "  background: transparent;"
                "}"
                "QLabel#TabText {"
                "  color: #ffffff;"
                "  font-weight: 700;"
                "  font-size: 13px;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QFrame#TabBarButton {"
                "  background-color: transparent;"
                "  border: 1px solid transparent;"
                "  border-radius: 8px;"
                "}"
                "QFrame#TabBarButton:hover {"
                "  background-color: rgba(255, 255, 255, 0.04);"
                "  border: 1px solid rgba(255, 255, 255, 0.06);"
                "}"
                "QLabel {"
                "  background-color: transparent;"
                "  background: transparent;"
                "}"
                "QLabel#TabText {"
                "  color: #8a99ad;"
                "  font-weight: 600;"
                "  font-size: 13px;"
                "}"
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.index)
        super().mousePressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Position indicator line at the bottom center of the tab
        width = self.width()
        indicator_width = int(width * 0.6)
        self.indicator_line.setGeometry(
            (width - indicator_width) // 2,
            self.height() - 2,
            indicator_width,
            2
        )


# ── Main combined window ────────────────────────────────────────────────

class MainWindow(QMainWindow):
    """Top-level main window wrapping Google Chat and Google Messages."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("anti-comms")
        self.resize(1150, 850)

        self.setWindowIcon(get_app_icon())

        # Core container
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── 1. Create Left-Justified Premium Top Bar ──
        self.top_bar = QWidget()
        self.top_bar.setObjectName("TopBar")
        self.top_bar.setFixedHeight(50)
        self.top_bar.setStyleSheet(
            "QWidget#TopBar {"
            "  background-color: #111317;"
            "  border-bottom: 1px solid rgba(255, 255, 255, 0.08);"
            "}"
        )
        top_layout = QHBoxLayout(self.top_bar)
        top_layout.setContentsMargins(18, 0, 18, 0)
        top_layout.setSpacing(14)

        # Tabs container (left-justified)
        self.tabs: list[TabBarButton] = []
        self.tabs_layout = QHBoxLayout()
        self.tabs_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs_layout.setSpacing(8)

        # Chat Tab Button
        self.chat_tab = TabBarButton(0, "Chat", get_resource_path("hicolor/icon_chat.svg"), self)
        self.chat_tab.clicked.connect(self._on_tab_clicked)
        self.tabs_layout.addWidget(self.chat_tab)
        self.tabs.append(self.chat_tab)

        # Messages Tab Button
        self.msg_tab = TabBarButton(1, "Messages", get_resource_path("hicolor/icon_msg.svg"), self)
        self.msg_tab.clicked.connect(self._on_tab_clicked)
        self.tabs_layout.addWidget(self.msg_tab)
        self.tabs.append(self.msg_tab)

        top_layout.addLayout(self.tabs_layout)
        top_layout.addStretch()  # Forces tabs to be left-justified

        main_layout.addWidget(self.top_bar)

        # ── 2. Stacked Content Widget ──
        self.stacked = QStackedWidget()
        main_layout.addWidget(self.stacked)

        # Shared Profile
        profile = get_profile()

        # Initialize Google Chat View
        self.chat_view = CustomWebEngineView()
        self.chat_page = CustomWebEnginePage(profile, self.chat_view)
        self.chat_view.setPage(self.chat_page)
        self.stacked.addWidget(self.chat_view)

        # Initialize Google Messages View
        self.msg_view = CustomWebEngineView()
        self.msg_page = CustomWebEnginePage(profile, self.msg_view)
        self.msg_view.setPage(self.msg_page)
        self.stacked.addWidget(self.msg_view)

        # ── 3. Login Overlays ──
        # Distinct overlay for each view, parameterized correctly
        self.chat_overlay = LoginOverlay(self, "Google Chat")
        self.chat_overlay.retry_clicked.connect(lambda: self._on_retry("chat"))
        self.chat_overlay.hide()

        self.msg_overlay = LoginOverlay(self, "Google Messages")
        self.msg_overlay.retry_clicked.connect(lambda: self._on_retry("msg"))
        self.msg_overlay.hide()

        # Auth states
        self._last_retry = {"chat": 0.0, "msg": 0.0}
        self._retry_count = {"chat": 0, "msg": 0}

        # Page connections
        self.chat_page.login_required.connect(lambda url: self._on_login_required("chat", url))
        self.msg_page.login_required.connect(lambda url: self._on_login_required("msg", url))

        # Title monitoring for unread badges
        self.chat_view.titleChanged.connect(self._on_chat_title_changed)
        self.msg_view.titleChanged.connect(self._on_msg_title_changed)

        # Select first tab by default
        self.current_index = 0
        self.tabs[0].set_active(True)
        self.stacked.setCurrentIndex(0)

        # Load URLs
        self.chat_view.setUrl(QUrl("https://chat.google.com/"))
        self.msg_view.setUrl(QUrl("https://messages.google.com/web/"))

    # ── Swapping & Title Operations ──────────────────────────────────────────

    def _on_tab_clicked(self, index: int) -> None:
        """Swap active views in the stacked layout."""
        if index == self.current_index:
            return

        # Deactivate previous
        self.tabs[self.current_index].set_active(False)

        # Activate current
        self.current_index = index
        self.tabs[index].set_active(True)
        self.stacked.setCurrentIndex(index)

        # Clear badges on click (since user is opening the app)
        self.tabs[index].clear_activity()

        # Update window title
        self._update_window_title()

    def _update_window_title(self) -> None:
        """Sync application title bar with active view title."""
        active_view = self.chat_view if self.current_index == 0 else self.msg_view
        view_title = active_view.title()

        if view_title:
            # Strip unread indicator prefix from OS window title bar to stay clean
            clean_title = re.sub(r'^\(\d+\)\s*', '', view_title)
            clean_title = re.sub(r'^•\s*', '', clean_title)
            self.setWindowTitle(f"anti-comms | {clean_title}")
        else:
            self.setWindowTitle("anti-comms")

    def _on_chat_title_changed(self, title: str) -> None:
        """Parse Chat page title for unread badges."""
        if self.current_index == 0:
            self._update_window_title()

        count, has_dot = self._parse_unread_activity(title)
        self.chat_tab.set_activity(count, has_dot)

    def _on_msg_title_changed(self, title: str) -> None:
        """Parse Messages page title for unread badges."""
        if self.current_index == 1:
            self._update_window_title()

        count, has_dot = self._parse_unread_activity(title)
        self.msg_tab.set_activity(count, has_dot)

    def _parse_unread_activity(self, title: str) -> tuple[int, bool]:
        """Extract unread count or dot indicator from browser page titles."""
        if not title:
            return 0, False

        # Match unread numbers like "(3) Google Chat" or "(12) Messages"
        count_match = re.search(r'^\((\d+)\)', title)
        if count_match:
            try:
                return int(count_match.group(1)), False
            except ValueError:
                pass

        # Check for unread dots like "• Google Chat" or "(•) Messages"
        if "•" in title or "●" in title or "(•)" in title:
            return 0, True

        return 0, False

    # ── Parameterized Authentication Flows ───────────────────────────────────

    def _on_login_required(self, service: str, url: QUrl) -> None:
        """Triggered when Google directs a page to sign in."""
        overlay = self.chat_overlay if service == "chat" else self.msg_overlay
        t_now = time.monotonic()

        # Infinite loop warning detection
        if t_now - self._last_retry[service] < 15:
            self._retry_count[service] += 1
            overlay.show_message(
                "Google still requires sign-in after importing cookies.\n"
                "Verify you are fully signed in to Google in your browser\n"
                "(not in Private / Incognito mode) and try again.",
                error=True,
            )
            overlay.setGeometry(self.stacked.rect())
            overlay.show()
            overlay.raise_()
            return

        self._retry_count[service] = 0
        
        # Clear existing cookies to prevent session state conflicts
        get_profile().cookieStore().deleteAllCookies()
        
        # Clear HTTP cache to prevent redirect loops or cached error pages
        get_profile().clearHttpCache()
        
        target_url = "https://chat.google.com/" if service == "chat" else "https://messages.google.com/web/"
        
        # Open in Firefox specifically if available (since Firefox stores unencrypted cookies),
        # otherwise fall back to the default system browser
        import shutil
        import subprocess
        if shutil.which("firefox"):
            subprocess.Popen(["firefox", target_url])
        else:
            QDesktopServices.openUrl(QUrl(target_url))

        overlay.clear_message()
        overlay.setGeometry(self.stacked.rect())
        overlay.show()
        overlay.raise_()

    def _on_retry(self, service: str) -> None:
        """Triggered when user clicks 'I've signed in' on service overlay."""
        overlay = self.chat_overlay if service == "chat" else self.msg_overlay
        self._last_retry[service] = time.monotonic()

        # Get profile cookie store (shared profile)
        store = get_profile().cookieStore()
        ok, message = import_cookies(store)

        if ok:
            overlay.show_message(message)
            # Allow time for cookies to propagate inside Chrome/WebEngine database
            QTimer.singleShot(1500, self._reload_both_after_auth)
        else:
            self._retry_count[service] += 1
            overlay.show_message(message, error=True)

    def _reload_both_after_auth(self) -> None:
        """Reload both Chat and Messages views since they share the cookie profile."""
        self.chat_overlay.hide()
        self.msg_overlay.hide()

        print("[auth] Cookies imported successfully. Reloading views...")
        self.chat_view.setUrl(QUrl("https://chat.google.com/"))
        self.msg_view.setUrl(QUrl("https://messages.google.com/web/"))

    # ── Window Lifecycle Operations ──────────────────────────────────────────

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Sizing overlays dynamically to stacked content region
        rect = self.stacked.geometry()
        if self.chat_overlay.isVisible():
            self.chat_overlay.setGeometry(rect)
        if self.msg_overlay.isVisible():
            self.msg_overlay.setGeometry(rect)

    def closeEvent(self, event) -> None:
        if self in _windows:
            _windows.remove(self)
        super().closeEvent(event)


# ── OS Entry point ────────────────────────────────────────────────────────

def main() -> None:
    # Disable Vulkan if causing renderer crashes/hangs on certain drivers
    os.environ["QT_QUICK_BACKEND"] = "software"

    # Conceal automation environment variables from Javascript detectors
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        "--disable-blink-features=AutomationControlled"
    )

    app = QApplication(sys.argv)
    app.setApplicationName("anti-comms")
    if sys.platform != "win32":
        app.setDesktopFileName("anti-comms.desktop")

    app.setWindowIcon(get_app_icon())

    main_window = MainWindow()
    _windows.append(main_window)
    main_window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
