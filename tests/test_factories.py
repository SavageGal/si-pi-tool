import pytest

from sipi.factories import FACTORIES, Factory, FactoryError, apply_factory, compare_layers, find_factory, own_layers
from sipi.signal import check_signals
from tests.test_signal import SOLID, board


@pytest.mark.parametrize("factory", FACTORIES, ids=lambda f: f.name)
def test_profiles_are_whole_boards(factory):
    assert factory.layers == factory.layers[::-1]
    assert not factory.layers[0][0] and f"{factory.copper_count} layers" in factory.name
    assert 1.4 < sum(mm for _, mm, _ in factory.layers) < 1.7 and factory.source


def test_a_factorys_layers_replace_the_boards():
    own, jlc = board(SOLID), find_factory("jlcpcb 4 7628")
    built = apply_factory(own, jlc)
    assert [s.name for s in built.stackup] == ["F.Mask", "F.Cu", "dielectric 1", "In1.Cu", "dielectric 2", "In2.Cu", "dielectric 3", "B.Cu", "B.Mask"]
    assert built.stackup[2].thickness == 0.2104 and built.stackup[2].epsilon_r == 4.4
    assert own.stackup[0].name == "F.Cu"  # the board given is left as it is
    # The plane is twice as far away, so the impedance goes up.
    change = compare_layers(jlc, check_signals(own), check_signals(built))
    (row,) = change.rows
    assert row[0] == "D" and row[3] == "pass" and int(row[4]) > int(row[2])


def test_the_boards_own_layers_typed_in_change_nothing():
    own = board(SOLID)
    typed = apply_factory(own, Factory("typed", own_layers(own)))
    assert check_signals(typed)[0].impedance == check_signals(own)[0].impedance


def test_a_board_without_layers_can_get_a_factorys():
    b = board(SOLID)
    b.stackup = []
    assert len(own_layers(b)) == 7
    assert check_signals(apply_factory(b, find_factory("osh 4")))[0].impedance


def test_what_does_not_fit_is_explained():
    with pytest.raises(FactoryError, match="6 copper layers, but this board has 4"):
        apply_factory(board(SOLID), find_factory("osh 6"))
    with pytest.raises(FactoryError, match="needs a thickness"):
        apply_factory(board(SOLID), Factory("typed", own_layers(board(SOLID))[:-1] + [("", None, None)]))
    with pytest.raises(FactoryError, match="more than one"):
        find_factory("jlcpcb")
    with pytest.raises(FactoryError, match="fits no"):
        find_factory("acme")
