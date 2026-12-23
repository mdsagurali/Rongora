from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings
import requests

from .github_actions import (
    GitHubActionsDispatchError,
    dispatch_referral_rewards_workflow,
)


@override_settings(
    GITHUB_ACTIONS_TOKEN="test-token",
    GITHUB_REPOSITORY="mdsagurali/Rongora",
    GITHUB_REFERRAL_REWARDS_WORKFLOW="process-referral-rewards.yml",
    GITHUB_ACTIONS_REF="main",
)
class GitHubActionsDispatchTests(SimpleTestCase):

    @patch("apps.growth.github_actions.requests.post")
    def test_successful_dispatch_returns_request_id(self, mock_post):
        mock_post.return_value = Mock(status_code=204)

        request_id = dispatch_referral_rewards_workflow()

        self.assertTrue(request_id)
        mock_post.assert_called_once()

        args, kwargs = mock_post.call_args
        self.assertEqual(
            args[0],
            "https://api.github.com/repos/mdsagurali/Rongora/"
            "actions/workflows/process-referral-rewards.yml/dispatches",
        )
        self.assertEqual(
            kwargs["headers"]["Authorization"],
            "Bearer test-token",
        )
        self.assertEqual(kwargs["json"]["ref"], "main")
        self.assertEqual(
            kwargs["json"]["inputs"]["request_id"],
            request_id,
        )
        self.assertEqual(kwargs["timeout"], 15)

    @override_settings(GITHUB_ACTIONS_TOKEN="")
    @patch("apps.growth.github_actions.requests.post")
    def test_missing_token_raises_dispatch_error(self, mock_post):
        with self.assertRaises(GitHubActionsDispatchError):
            dispatch_referral_rewards_workflow()

        mock_post.assert_not_called()

    @patch("apps.growth.github_actions.requests.post")
    def test_github_rejection_raises_dispatch_error(self, mock_post):
        mock_post.return_value = Mock(status_code=403)

        with self.assertRaises(GitHubActionsDispatchError):
            dispatch_referral_rewards_workflow()

    @patch("apps.growth.github_actions.requests.post")
    def test_network_error_raises_dispatch_error(self, mock_post):
        mock_post.side_effect = requests.exceptions.Timeout

        with self.assertRaises(GitHubActionsDispatchError):
            dispatch_referral_rewards_workflow()
