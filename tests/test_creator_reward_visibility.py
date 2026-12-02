"""Tous les créateurs restent visibles ; le fondateur décide dans le suivi."""

import ast
from pathlib import Path
import re
import sys
import unicodedata
import unittest

import pandas as pd
from pandas.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import calculate_creator_rewards


CONSULTING_EMAIL = "consulting.and.event@gmail.com"
LEGACY_REASON = "Groupe exclu des récompenses créateurs"


def load_reward_functions():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    functions = {
        "restore_legacy_creator_reward_exclusions", "clean_reward_tracking_rows",
        "build_reward_tracking_table", "reward_creator_key",
        "merge_collective_reward_tracking_rows", "normalize_group_name",
    }
    nodes = []
    for node in ast.parse(app_path.read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name in functions:
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "REWARD_TRACKING_COLUMNS"
            for target in node.targets
        ):
            nodes.append(node)
    namespace = {
        "pd": pd, "re": re, "unicodedata": unicodedata,
        "calculate_creator_rewards": calculate_creator_rewards,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(app_path), "exec"), namespace)
    return namespace


class CreatorRewardVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions = load_reward_functions()

    def setUp(self):
        self.source = pd.DataFrame([
            {
                "Pseudo": name, "Groupe": group, "Agent": agent,
                "Diamants": diamonds, "Heures LIVE": 80, "Jours valides": 22,
                "Statut échelon": "Maintien", "Statut évolution": "Maintien",
            }
            for name, group, agent, diamonds in [
                ("sans_groupe", " Dans   Aucun Groupe ", CONSULTING_EMAIL, 200_000),
                ("mail_groupe", CONSULTING_EMAIL, "autre@example.com", 200_000),
                ("mail_agent", "Équipe Alpha", CONSULTING_EMAIL, 200_000),
                ("normal", "Équipe Beta", "autre@example.com", 200_000),
                ("petit", "dans aucun groupe", CONSULTING_EMAIL, 10_000),
            ]
        ], index=[7, 15, 23, 42, 99])
        self.rewards = calculate_creator_rewards(self.source, 5)
        self.rewards["Mode paiement"] = "Diamants"

    def saved_row(self):
        return {
            "Créateur": "sans_groupe", "Groupe": "dans aucun groupe",
            "Date": "10/12/2026", "Heure": "18:30", "Type d’événement": "Match",
            "Récompense créateur": 0,
            "Rémunération consultant / responsable": 500,
            "Récompense validée": False, "Récompense refusée": True,
        }

    def test_group_and_email_do_not_zero_otherwise_eligible_rewards(self):
        self.assertEqual(self.rewards.loc[[7, 15, 23, 42], "Rémunération 💎"].tolist(), [3000] * 4)
        self.assertTrue(self.rewards["Compté hiérarchie"].eq("Oui").all())
        self.assertFalse(self.rewards["Motif rémunération"].eq(LEGACY_REASON).any())
        self.assertNotIn("Rémunération 💎", self.source.columns)

    def test_all_creators_appear_without_being_approved_automatically(self):
        table = self.functions["build_reward_tracking_table"](self.rewards)
        self.assertEqual(table["Créateur"].tolist(), self.source["Pseudo"].tolist())
        self.assertFalse(table["Récompense validée"].any())
        self.assertFalse(table["Récompense refusée"].any())
        self.assertEqual(table.set_index("Créateur").loc["petit", "Récompense créateur"], 0)

    def test_saved_schedules_and_decisions_survive_rebuilding(self):
        saved = self.saved_row()
        table = self.functions["build_reward_tracking_table"](self.rewards, [saved])
        restored = table.set_index("Créateur").loc["sans_groupe"]
        for column in ("Date", "Heure", "Type d’événement", "Récompense validée", "Récompense refusée"):
            self.assertEqual(restored[column], saved[column])
        self.assertEqual(restored["Total récompense"], 3500)
        rebuilt = self.functions["build_reward_tracking_table"](self.rewards, table.to_dict("records"))
        assert_frame_equal(table, rebuilt)
        self.assertEqual(rebuilt["Créateur"].nunique(), len(rebuilt))

    def test_saved_group_and_email_rows_remain_visible_without_local_import(self):
        email_row = {**self.saved_row(), "Créateur": "mail_groupe", "Groupe": CONSULTING_EMAIL}
        table = self.functions["build_reward_tracking_table"](pd.DataFrame(), [self.saved_row(), email_row])
        self.assertEqual(table["Créateur"].tolist(), ["sans_groupe", "mail_groupe"])

    def test_founder_can_validate_or_refuse_and_save_all_creators(self):
        baseline = self.functions["build_reward_tracking_table"](self.rewards).to_dict("records")
        local = [dict(row) for row in baseline]
        local[0]["Récompense validée"] = True
        local[1]["Récompense refusée"] = True
        merged = self.functions["merge_collective_reward_tracking_rows"](
            baseline, local, baseline, self.source["Pseudo"].tolist(),
            can_update_reward_status=True,
        )
        self.assertEqual(len(merged), len(self.source))
        self.assertTrue(merged[0]["Récompense validée"])
        self.assertTrue(merged[1]["Récompense refusée"])

    def test_collaborators_cannot_change_existing_founder_decisions(self):
        baseline = self.functions["clean_reward_tracking_rows"]([self.saved_row()])
        local = [{**baseline[0], "Récompense validée": True, "Récompense refusée": False}]
        merged = self.functions["merge_collective_reward_tracking_rows"](
            baseline, local, baseline, ["sans_groupe"], can_update_reward_status=False,
        )
        self.assertFalse(merged[0]["Récompense validée"])
        self.assertTrue(merged[0]["Récompense refusée"])

    def test_legacy_session_is_restored_without_overwriting_other_manual_choices(self):
        cached = self.rewards.copy()
        cached["Rémunération calculée 💎"] = cached["Rémunération 💎"]
        cached["Inclure rémunération créateur"] = "Oui"
        cached.loc[[7, 99], "Motif rémunération"] = LEGACY_REASON
        cached.loc[[7, 99], ["Taux de base", "Bonus activité", "Rémunération 💎", "Rémunération calculée 💎"]] = 0
        cached.loc[[7, 99, 42], "Inclure rémunération créateur"] = "Non"
        cached.loc[42, "Rémunération 💎"] = 0
        cached.loc[7, "Mode paiement"] = "Facture €"
        original = cached.copy(deep=True)
        restored = self.functions["restore_legacy_creator_reward_exclusions"](cached, 5)
        self.assertEqual(restored.loc[7, "Rémunération calculée 💎"], 3000)
        self.assertEqual(restored.loc[7, "Inclure rémunération créateur"], "Oui")
        self.assertEqual(restored.loc[7, "Mode paiement"], "Facture €")
        self.assertEqual(restored.loc[99, "Rémunération 💎"], 0)
        assert_frame_equal(restored.loc[[15, 23, 42]], original.loc[[15, 23, 42]])
        assert_frame_equal(cached, original)
        restored.loc[7, "Inclure rémunération créateur"] = "Non"
        restored.loc[7, "Rémunération 💎"] = 0
        assert_frame_equal(
            restored,
            self.functions["restore_legacy_creator_reward_exclusions"](restored, 5),
        )

    def test_invoice_payment_keeps_creator_visible_with_no_diamond_delivery(self):
        self.rewards.loc[7, "Mode paiement"] = "Facture €"
        table = self.functions["build_reward_tracking_table"](self.rewards)
        self.assertIn("sans_groupe", table["Créateur"].tolist())
        self.assertEqual(table.set_index("Créateur").loc["sans_groupe", "Récompense créateur"], 0)


if __name__ == "__main__":
    unittest.main()
