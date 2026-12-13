from app.spotify import same_account


def test_stable_account_identity_and_legacy_fallback():
    assert same_account(
        {"account_id": "account-a", "id": "old"},
        {"account_id": "account-a", "id": "new"},
    )
    assert not same_account(
        {"account_id": "account-a", "id": "same"},
        {"account_id": "account-b", "id": "same"},
    )
    assert same_account({"id": "legacy"}, {"id": "legacy", "account_id": "stable"})
    assert not same_account({"id": "legacy"}, {"id": "other"})
    assert not same_account({}, {})
