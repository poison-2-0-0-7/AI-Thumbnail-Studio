import imaplib
import socket
from unittest.mock import Mock

import pytest

from modules.titan_account_manager import TitanAccountManager, TitanAccountStatus


@pytest.fixture
def mailbox(tmp_path, monkeypatch):
    manager = TitanAccountManager(
        registry_path=tmp_path / "accounts.json",
        vault_path=tmp_path / "vault.json",
        auto_migrate_legacy=False,
    )
    # Test the verification flow without reading or updating the user's vault.
    monkeypatch.setattr(manager.vault, "store_credential", lambda account_id, password: "fixture")
    monkeypatch.setattr(manager, "get_account_password", lambda identifier: "fixture-password")
    account, _, _ = manager.add_account(
        email="sender@example.com", password="fixture-password", verify_immediately=False,
    )
    return manager, account


def test_verification_checks_drafts_and_logs_out_without_closing_mailbox(mailbox, monkeypatch):
    manager, account = mailbox
    imap = Mock()
    imap.login.return_value = ("OK", [])
    imap.select.return_value = ("OK", [])
    monkeypatch.setattr(imaplib, "IMAP4_SSL", Mock(return_value=imap))

    result = manager.test_account(account.id)

    assert result[0] and result[1] == TitanAccountStatus.READY
    imap.select.assert_called_once_with('"Drafts"')
    imap.logout.assert_called_once_with()
    imap.close.assert_not_called()


@pytest.mark.parametrize("fault, status", [
    (imaplib.IMAP4.error("Authentication failed"), TitanAccountStatus.AUTHENTICATION_FAILED),
    (socket.timeout("IMAP timed out"), TitanAccountStatus.CONNECTION_ERROR),
])
def test_verification_reports_authentication_failure_or_timeout(mailbox, monkeypatch, fault, status):
    manager, account = mailbox
    imap = Mock()
    imap.login.side_effect = fault
    monkeypatch.setattr(imaplib, "IMAP4_SSL", Mock(return_value=imap))

    ok, actual, _ = manager.test_account(account.id)

    assert not ok and actual == status
    imap.select.assert_not_called()
    imap.logout.assert_called_once_with()
