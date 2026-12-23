import uuid

import requests
from django.conf import settings


class GitHubActionsDispatchError(Exception):
    """Raised when GitHub Actions cannot be dispatched."""


def dispatch_referral_rewards_workflow():
    token = settings.GITHUB_ACTIONS_TOKEN
    repository = settings.GITHUB_REPOSITORY
    workflow = settings.GITHUB_REFERRAL_REWARDS_WORKFLOW
    ref = settings.GITHUB_ACTIONS_REF

    if not token:
        raise GitHubActionsDispatchError(
            "GitHub Actions token is not configured."
        )

    if not repository or "/" not in repository:
        raise GitHubActionsDispatchError(
            "GitHub repository configuration is invalid."
        )

    request_id = str(uuid.uuid4())

    url = (
        f"https://api.github.com/repos/{repository}"
        f"/actions/workflows/{workflow}/dispatches"
    )

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    payload = {
        "ref": ref,
        "inputs": {
            "request_id": request_id,
        },
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=15,
        )
    except requests.RequestException as exc:
        raise GitHubActionsDispatchError(
            "Could not connect to GitHub Actions."
        ) from exc

    if response.status_code != 204:
        raise GitHubActionsDispatchError(
            "GitHub Actions rejected the workflow dispatch "
            f"(HTTP {response.status_code})."
        )

    return request_id
