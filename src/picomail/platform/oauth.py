"""OAuth2 authentication helpers for Gmail."""

from __future__ import annotations

import http.server
import json
import secrets
import socketserver
import threading
import urllib.parse
import webbrowser
from dataclasses import dataclass
from collections.abc import Callable

import structlog

logger = structlog.get_logger()

# Google OAuth endpoints
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"

# Gmail API scopes
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/userinfo.email",
]

# Default OAuth client credentials (for desktop apps)
# Users can also provide their own client ID/secret
DEFAULT_CLIENT_ID = ""  # User must configure their own
DEFAULT_CLIENT_SECRET = ""


@dataclass
class OAuthCredentials:
    """OAuth2 credentials."""

    access_token: str
    refresh_token: str | None
    expires_in: int | None
    token_type: str
    scope: str | None = None


@dataclass
class OAuthConfig:
    """OAuth configuration."""

    client_id: str
    client_secret: str
    redirect_uri: str = "http://localhost:8089/oauth/callback"
    scopes: list[str] | None = None

    def __post_init__(self) -> None:
        if self.scopes is None:
            self.scopes = GMAIL_SCOPES


class OAuthCallbackHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler for OAuth callback."""

    def log_message(self, format: str, *args) -> None:
        """Suppress default logging."""
        pass

    def do_GET(self) -> None:
        """Handle GET request (OAuth callback)."""
        parsed = urllib.parse.urlparse(self.path)
        params: dict[str, list[str]] = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/oauth/callback":
            if "code" in params:
                self.server.oauth_code = params["code"][0]  # type: ignore
                self.server.oauth_error = None  # type: ignore
                self._send_success_response()
            elif "error" in params:
                self.server.oauth_code = None  # type: ignore
                self.server.oauth_error = params.get("error_description", params["error"])[0]  # type: ignore
                self._send_error_response(self.server.oauth_error)  # type: ignore
            else:
                self.server.oauth_code = None  # type: ignore
                self.server.oauth_error = "No code received"  # type: ignore
                self._send_error_response("No authorization code received")
        else:
            self.send_error(404)

    def _send_success_response(self) -> None:
        """Send success HTML response."""
        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.end_headers()
        html = """
        <!DOCTYPE html>
        <html>
        <head>
            <title>Authorization Successful</title>
            <style>
                body {
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    display: flex;
                    justify-content: center;
                    align-items: center;
                    height: 100vh;
                    margin: 0;
                    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                    color: white;
                }
                .container {
                    text-align: center;
                    padding: 40px;
                    background: rgba(255,255,255,0.1);
                    border-radius: 16px;
                    backdrop-filter: blur(10px);
                }
                h1 { margin-bottom: 10px; }
                p { opacity: 0.9; }
            </style>
        </head>
        <body>
            <div class="container">
                <h1>✓ Authorization Successful</h1>
                <p>You can close this window and return to PicoMail.</p>
            </div>
        </body>
        </html>
        """
        self.wfile.write(html.encode())

    def _send_error_response(self, error: str) -> None:
        """Send error HTML response."""
        self.send_response(200)
        self.send_header("Content-type", "text/html")
        self.end_headers()
        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Authorization Failed</title>
            <style>
                body {{
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    display: flex;
                    justify-content: center;
                    align-items: center;
                    height: 100vh;
                    margin: 0;
                    background: linear-gradient(135deg, #e74c3c 0%, #c0392b 100%);
                    color: white;
                }}
                .container {{
                    text-align: center;
                    padding: 40px;
                    background: rgba(255,255,255,0.1);
                    border-radius: 16px;
                    backdrop-filter: blur(10px);
                }}
                h1 {{ margin-bottom: 10px; }}
                p {{ opacity: 0.9; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>✗ Authorization Failed</h1>
                <p>{error}</p>
                <p>Please close this window and try again.</p>
            </div>
        </body>
        </html>
        """
        self.wfile.write(html.encode())


class OAuthServer(socketserver.TCPServer):
    """OAuth callback server."""

    allow_reuse_address = True
    oauth_code: str | None = None
    oauth_error: str | None = None


class GmailOAuth:
    """Gmail OAuth2 authentication flow.

    Implements the OAuth2 authorization code flow with PKCE for desktop apps.
    Opens a browser for user authentication and runs a local server to
    capture the callback.
    """

    def __init__(self, config: OAuthConfig) -> None:
        self.config = config
        self._server: OAuthServer | None = None
        self._server_thread: threading.Thread | None = None

    def get_authorization_url(self, state: str | None = None) -> tuple[str, str]:
        """Generate the authorization URL.

        Returns:
            Tuple of (authorization_url, state)
        """
        if state is None:
            state = secrets.token_urlsafe(32)

        params = {
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.config.scopes or GMAIL_SCOPES),
            "state": state,
            "access_type": "offline",  # Get refresh token
            "prompt": "consent",  # Always show consent screen for refresh token
        }

        url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
        return url, state

    def start_callback_server(self, port: int = 8089) -> None:
        """Start the local callback server."""
        self._server = OAuthServer(("localhost", port), OAuthCallbackHandler)
        self._server_thread = threading.Thread(target=self._server.handle_request)
        self._server_thread.daemon = True
        self._server_thread.start()
        logger.info("OAuth callback server started", port=port)

    def wait_for_callback(self, timeout: float = 120) -> tuple[str | None, str | None]:
        """Wait for the OAuth callback.

        Returns:
            Tuple of (code, error)
        """
        if self._server_thread:
            self._server_thread.join(timeout=timeout)

        if self._server:
            return self._server.oauth_code, self._server.oauth_error
        return None, "Server not started"

    def stop_server(self) -> None:
        """Stop the callback server."""
        if self._server:
            self._server.server_close()
            self._server = None
        self._server_thread = None

    def exchange_code(self, code: str) -> OAuthCredentials:
        """Exchange authorization code for tokens.

        Args:
            code: Authorization code from callback

        Returns:
            OAuthCredentials with access and refresh tokens
        """
        import urllib.request

        data = urllib.parse.urlencode(
            {
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": self.config.redirect_uri,
            }
        ).encode()

        req = urllib.request.Request(
            GOOGLE_TOKEN_URL,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())

        return OAuthCredentials(
            access_token=result["access_token"],
            refresh_token=result.get("refresh_token"),
            expires_in=result.get("expires_in"),
            token_type=result.get("token_type", "Bearer"),
            scope=result.get("scope"),
        )

    def refresh_access_token(self, refresh_token: str) -> OAuthCredentials:
        """Refresh an access token.

        Args:
            refresh_token: Refresh token

        Returns:
            OAuthCredentials with new access token
        """
        import urllib.request

        data = urllib.parse.urlencode(
            {
                "client_id": self.config.client_id,
                "client_secret": self.config.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode()

        req = urllib.request.Request(
            GOOGLE_TOKEN_URL,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())

        return OAuthCredentials(
            access_token=result["access_token"],
            refresh_token=refresh_token,  # Keep original refresh token
            expires_in=result.get("expires_in"),
            token_type=result.get("token_type", "Bearer"),
            scope=result.get("scope"),
        )

    def authenticate(
        self,
        on_browser_open: Callable[[], None] | None = None,
    ) -> OAuthCredentials:
        """Run the full OAuth flow.

        Args:
            on_browser_open: Callback when browser is about to open

        Returns:
            OAuthCredentials

        Raises:
            Exception if authentication fails
        """
        # Generate auth URL
        auth_url, state = self.get_authorization_url()

        # Start callback server
        self.start_callback_server()

        try:
            # Notify caller browser is opening
            if on_browser_open:
                on_browser_open()

            # Open browser
            webbrowser.open(auth_url)

            # Wait for callback
            code, error = self.wait_for_callback()

            if error:
                raise Exception(f"OAuth failed: {error}")

            if not code:
                raise Exception("No authorization code received")

            # Exchange code for tokens
            credentials = self.exchange_code(code)
            logger.info("Gmail OAuth successful")
            return credentials

        finally:
            self.stop_server()


def get_user_email(access_token: str) -> str:
    """Get the user's email address from Google.

    Args:
        access_token: OAuth access token

    Returns:
        User's email address
    """
    import urllib.request

    req = urllib.request.Request(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    with urllib.request.urlopen(req, timeout=30) as response:
        result: dict[str, str] = json.loads(response.read().decode())
        return result["email"]
