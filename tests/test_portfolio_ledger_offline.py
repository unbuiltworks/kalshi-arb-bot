from decimal import Decimal as D
from unittest import TestCase

from research.portfolio_ledger import Ledger, ZERO


class TestLedger(TestCase):
    def test_reserved_once_then_spent_on_fill(self):
        g = Ledger(".02")
        g.admit("UP", ".20", ".12", D(".012"), D(".50"))
        self.assertEqual(g.left(), D(".008"))
        g.refresh({"UP": D(".50"), "DOWN": D(".50")}, {("UP", D(".20"))})
        self.assertEqual((g.spent, g.left()), (ZERO, D(".008")))
        g.refresh({"UP": D(".62"), "DOWN": D(".50")}, set())
        self.assertEqual((g.spent, g.left(), g.open), (D(".012"), D(".008"), []))

    def test_partial_fill_then_confirmed_cancel_releases_only_the_remainder(self):
        g = Ledger(".02")
        g.admit("UP", ".20", ".12", D(".012"), D(".50"))
        g.refresh({"UP": D(".56"), "DOWN": D(".50")}, {("UP", D(".20"))})      # half filled, cancel pending
        self.assertEqual(g.left(), D(".008"))
        g.refresh({"UP": D(".56"), "DOWN": D(".50")}, set())                    # cancel confirmed
        self.assertEqual((g.spent, g.left()), (D(".006"), D(".014")))

    def test_unfilled_cancel_releases_everything(self):
        g = Ledger(".01")
        g.admit("DOWN", ".30", ".10", D(".01"), D(".50"))
        self.assertEqual(g.left(), ZERO)
        g.refresh({"UP": D(".50"), "DOWN": D(".50")}, set())
        self.assertEqual((g.spent, g.left()), (ZERO, D(".01")))

    def test_spent_never_comes_back_on_a_rebound_or_a_restart(self):
        g = Ledger(".01")
        g.admit("UP", ".20", ".10", D(".01"), D(".50"))
        g.refresh({"UP": D(".60"), "DOWN": D(".50")}, set())
        g.refresh({"UP": D(".60"), "DOWN": D(".60")}, set())                    # balanced again, floor rebounded
        self.assertEqual(g.left(), ZERO)
        self.assertEqual(Ledger.load(g.dump()).left(), ZERO)

    def test_restart_keeps_an_outstanding_reservation(self):
        g = Ledger(".04")
        g.admit("UP", ".20", ".10", D(".015"), D(".50"))
        h = Ledger.load(g.dump())
        self.assertEqual(h.left(), D(".025"))
        h.refresh({"UP": D(".50"), "DOWN": D(".50")}, {("UP", D(".20"))})
        self.assertEqual(h.left(), D(".025"))

    def test_zero_allowance_and_no_charge(self):
        g = Ledger("0")
        g.admit("UP", ".20", ".10", ZERO, D(".50"))
        self.assertEqual((g.left(), g.open), (ZERO, []))
