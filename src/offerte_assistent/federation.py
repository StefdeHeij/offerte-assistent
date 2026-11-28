"""Sign in to Anthropic from Google Cloud Run without an API key (Workload Identity Federation).

On Cloud Run the app runs as its own Google service account. Google's metadata server hands
out short-lived identity tokens for that account. The Anthropic SDK trades such a token for an
Anthropic access token, if a federation rule in the Anthropic Console says this exact service
account may (matched on its numeric ID and e-mail). No secret is stored anywhere.

Settings (not secret), set by Terraform on the Cloud Run service:
  ANTHROPIC_FEDERATION_RULE_ID  fdrl_...  the rule created in the Console
  ANTHROPIC_ORGANIZATION_ID     the Anthropic organization's UUID
  ANTHROPIC_SERVICE_ACCOUNT_ID  svac_...  (optional) the Anthropic service account of the rule
  ANTHROPIC_WORKSPACE_ID        wrkspc_... (optional) only if the rule covers several workspaces
"""

import logging
import os
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

METADATA_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
AUDIENCE = "https://api.anthropic.com"  # the Anthropic federation rule checks this


def configured() -> bool:
    """True on Cloud Run with the federation settings present. (With a token file instead,
    ANTHROPIC_IDENTITY_TOKEN_FILE, the SDK handles federation by itself.)"""
    return bool(
        os.environ.get("K_SERVICE")
        and os.environ.get("ANTHROPIC_FEDERATION_RULE_ID")
        and os.environ.get("ANTHROPIC_ORGANIZATION_ID")
        and not os.environ.get("ANTHROPIC_IDENTITY_TOKEN")
        and not os.environ.get("ANTHROPIC_IDENTITY_TOKEN_FILE")
    )


def google_identity_token() -> str:
    """A fresh Google ID token for the app's service account, with the e-mail claim the rule matches.
    The SDK calls this again whenever its Anthropic token is about to expire."""
    import anthropic

    query = urllib.parse.urlencode({"audience": AUDIENCE, "format": "full"})
    request = urllib.request.Request(f"{METADATA_URL}?{query}", headers={"Metadata-Flavor": "Google"})
    # Straight to the metadata server, never through a proxy from the environment.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return response.read().decode().strip()
    except OSError as exc:
        # As an Anthropic error, so the app treats it like any other sign-in problem:
        # Claude counts as unavailable and the chat falls back to the questionnaire.
        code = getattr(exc, "code", None)  # the HTTP status, for an HTTPError
        detail = f"{type(exc).__name__}" + (f" {code}" if code else "")
        log.warning("google identity token failed", extra={"error": detail})
        raise anthropic.AnthropicError(f"Google metadata server: {detail}") from None


def credentials():
    from anthropic.lib.credentials import WorkloadIdentityCredentials

    return WorkloadIdentityCredentials(
        identity_token_provider=google_identity_token,
        federation_rule_id=os.environ["ANTHROPIC_FEDERATION_RULE_ID"],
        organization_id=os.environ["ANTHROPIC_ORGANIZATION_ID"],
        service_account_id=os.environ.get("ANTHROPIC_SERVICE_ACCOUNT_ID") or None,
        workspace_id=os.environ.get("ANTHROPIC_WORKSPACE_ID") or None,
    )
