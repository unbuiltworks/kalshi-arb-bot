from src import pmus_sports_reward_kinds as K


def test_kind_of():
    assert K.kind_of("basketball_team_full_game_winner") == "moneyline"
    assert K.kind_of("soccer_team_full_time_winner") == "moneyline"
    assert K.kind_of("moneyline") == "moneyline"
    assert K.kind_of("basketball_team_full_game_spread") == "spread"
    assert K.kind_of("basketball_team_full_game_total") == "total"
    assert K.kind_of("basketball_game_race_to_points") == "total"
    assert K.kind_of("hockey_player_points") == "prop"
    assert K.kind_of("basketball_player_points_rebounds_assists") == "prop"
    assert K.kind_of("table_tennis_set_2_winner") == "other_derivative"
    assert K.kind_of("futures") == "futures"
    assert K.kind_of(None) == "other_derivative"


def test_inventory_counts_and_medians():
    mk = {"a": {"type": "hockey_player_points"},
          "b": {"type": "hockey_player_goals"},
          "c": {"type": "basketball_team_full_game_spread"}}
    pr = {"a": {"timePeriods": [{"period": "live", "rewardPool": 26,
                                 "targetSize": 1600, "maxSpread": None,
                                 "discountFactor": 0.5}]},
          "b": {"timePeriods": [{"period": "live", "rewardPool": 30,
                                 "targetSize": 1600, "maxSpread": 0.05,
                                 "discountFactor": 0.5}]}}
    inv = K.inventory(mk, pr)
    assert inv["prop"]["markets"] == 2 and inv["prop"]["eligible"] == 2
    assert inv["spread"]["markets"] == 1 and inv["spread"]["eligible"] == 0
    live = inv["prop"]["by_period"]["live"]
    assert live["n"] == 2 and live["pool_median"] == 28.0
    assert live["pool_sum"] == 56.0 and live["maxSpread_unset"] == 1


def test_not_imported_by_engine():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1] / "src" / \
        "pmus_sports_two_sided.py"
    assert "pmus_sports_reward_kinds" not in src.read_text()


def test_modelled_rate():
    assert K.modelled_usd_per_contract_hour(12, 3, 0.5, 0.5) == 1.0
    assert K.modelled_usd_per_contract_hour(12, 0, 1, 1) == 0.0
