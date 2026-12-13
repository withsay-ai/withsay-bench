from wsbench import __main__, runcard


def test_dev_card_parses_and_is_usable(capsys):
    card = runcard.load(runcard.DEV_CARD)
    assert runcard.check(card) == []
    assert runcard.blanks(card) == ["service_budget_ms"]
    assert __main__.main(["runcard", "check", str(runcard.DEV_CARD)]) == 0
    assert "blank: service_budget_ms" in capsys.readouterr().out


def test_a_blank_field_is_listed():
    card = runcard.load(runcard.DEV_CARD)
    card["truth"]["resolver"] = ""
    del card["release"]["rollback_owner"]
    assert {"truth.resolver", "release.rollback_owner"} <= set(runcard.blanks(card))


def test_acceptance_with_a_blank_is_refused():
    card = runcard.load(runcard.DEV_CARD) | {"kind": "acceptance"}
    (error,) = runcard.check(card)
    assert "service_budget_ms" in error and "truth.reviewer_1" in error  # a placeholder name is not a decision
