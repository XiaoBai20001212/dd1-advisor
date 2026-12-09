"""Shared realistic DD1 fixtures for dd1_calc unit and end-to-end tests (real game IDs only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dd1_calc.gamedata import GameData


def make_sample_gamedata_dict() -> dict[str, Any]:
    """Build a compact but realistic normalized GameData dictionary using real DD1 IDs."""
    return {
        "schema_version": 2,
        "game_fingerprint": "fixture_fp_v1",
        "extracted_at": "2026-01-01T00:00:00Z",
        "rules": {
            "cutoff_always_miss": 0.0,
            "cutoff_always_hit": 0.95,
            "initiative_base": 8,
            "player_crit_multiplier": 1.5,
            "monster_crit_multiplier": 1.5,
        },
        "buffs": {
            "TRINKET_SPD_B1": {"id": "TRINKET_SPD_B1", "stat_type": "combat_stat_add", "stat_sub_type": "speed_rating", "amount": 1.0, "rule_type": "always"},
            "ACC5": {"id": "ACC5", "stat_type": "combat_stat_add", "stat_sub_type": "attack_rating", "amount": 0.05, "rule_type": "always"},
            "TRINKET_focus_ring_ACC_BUFF": {"id": "TRINKET_focus_ring_ACC_BUFF", "stat_type": "combat_stat_add", "stat_sub_type": "attack_rating", "amount": 0.10, "rule_type": "always"},
            "TRINKET_focus_ring_CRIT_BUFF": {"id": "TRINKET_focus_ring_CRIT_BUFF", "stat_type": "combat_stat_add", "stat_sub_type": "crit_chance", "amount": 0.05, "rule_type": "always"},
            "TRINKET_DEF_D1": {"id": "TRINKET_DEF_D1", "stat_type": "combat_stat_add", "stat_sub_type": "defense_rating", "amount": -0.02, "rule_type": "always"},
            "TRINKET_DEF_D3": {"id": "TRINKET_DEF_D3", "stat_type": "combat_stat_add", "stat_sub_type": "defense_rating", "amount": -0.08, "rule_type": "always"},
            "TRINKET_BLIGHTRESIST_B1": {"id": "TRINKET_BLIGHTRESIST_B1", "stat_type": "resistance", "stat_sub_type": "poison", "amount": 0.20, "rule_type": "always"},
            "TRINKET_BLEEDRESIST_D2": {"id": "TRINKET_BLEEDRESIST_D2", "stat_type": "resistance", "stat_sub_type": "bleed", "amount": -0.20, "rule_type": "always"},
            "TRINKET_BLIGHTSKILL_B1": {"id": "TRINKET_BLIGHTSKILL_B1", "stat_type": "poison_chance", "stat_sub_type": "", "amount": 0.20, "rule_type": "always"},
            "TRINKET_STUNSKILL_B1": {"id": "TRINKET_STUNSKILL_B1", "stat_type": "stun_chance", "stat_sub_type": "", "amount": 0.10, "rule_type": "always"},
            "TRINKET_STUNSKILL_B2": {"id": "TRINKET_STUNSKILL_B2", "stat_type": "stun_chance", "stat_sub_type": "", "amount": 0.20, "rule_type": "always"},
            "TRINKET_rangedonly_ACC_B2": {"id": "TRINKET_rangedonly_ACC_B2", "stat_type": "combat_stat_add", "stat_sub_type": "attack_rating", "amount": 0.10, "rule_type": "rangedonly"},
            "TRINKET_blasphemous_vial_STRESS_D1": {"id": "TRINKET_blasphemous_vial_STRESS_D1", "stat_type": "stress_dmg_received_percent", "stat_sub_type": "", "amount": 0.25, "rule_type": "always"},
            "dd_talisman_dmg_buff": {"id": "dd_talisman_dmg_buff", "stat_type": "damage_received_percent", "stat_sub_type": "", "amount": -1.0, "rule_type": "skill", "rule_string": "darkest_eye"},
            "dd_talisman_stress_buff": {"id": "dd_talisman_stress_buff", "stat_type": "stress_dmg_received_percent", "stat_sub_type": "", "amount": -1.0, "rule_type": "skill", "rule_string": "darkest_eye"},
            "RUINS_STRESS": {"id": "RUINS_STRESS", "stat_type": "stress_dmg_received_percent", "stat_sub_type": "", "amount": 0.20, "rule_type": "in_dungeon", "rule_string": "crypts"},
            "UNHOLY_SLAYER_ACC": {"id": "UNHOLY_SLAYER_ACC", "stat_type": "combat_stat_add", "stat_sub_type": "attack_rating", "amount": 0.10, "rule_type": "monsterType", "rule_string": "unholy"},
            "TRINKET_EATSASTWO": {"id": "TRINKET_EATSASTWO", "stat_type": "food_consumption_percent", "stat_sub_type": "", "amount": 1.0, "rule_type": "always"},
            "QUIRK_stress_above_EATING_D": {"id": "QUIRK_stress_above_EATING_D", "stat_type": "food_consumption_percent", "stat_sub_type": "", "amount": 1.0, "rule_type": "stress_above", "rule_float": 50.0},
            "QUIRK_stress_above_EATING_B": {"id": "QUIRK_stress_above_EATING_B", "stat_type": "food_consumption_percent", "stat_sub_type": "", "amount": -1.0, "rule_type": "stress_above", "rule_float": 50.0},
            "TRINKET_fasting_seal_EATSASZERO": {"id": "TRINKET_fasting_seal_EATSASZERO", "stat_type": "food_consumption_percent", "stat_sub_type": "", "amount": -1.0, "rule_type": "always"},
            "EXOTIC_BUFF": {"id": "EXOTIC_BUFF", "stat_type": "ignore_stealth", "stat_sub_type": "", "amount": 1.0, "rule_type": "always"},
            "AFFLICTED_ONLY": {"id": "AFFLICTED_ONLY", "stat_type": "combat_stat_add", "stat_sub_type": "speed_rating", "amount": 3.0, "rule_type": "afflicted"},
        },
        "effects": {
            "Stun 1": {"name": "Stun 1", "target": "target", "chance": 1.0, "stun": True},
            "PD Stun 1": {"name": "PD Stun 1", "target": "target", "chance": 1.10, "stun": True},
            "PD Blight 1": {"name": "PD Blight 1", "target": "target", "chance": 1.0, "dot_poison": 4},
            "Bleed 1": {"name": "Bleed 1", "target": "target", "chance": 1.0, "dot_bleed": 2},
            "Cure": {"name": "Cure", "target": "target", "chance": 1.0, "cure": True},
            "Crusader HealStress 1": {"name": "Crusader HealStress 1", "target": "target", "chance": 1.0, "stress_heal": 5.0},
            "Crusader Light 1": {"name": "Crusader Light 1", "target": "global", "chance": 1.0, "torch_delta": 5},
            "Dazzling Light 1": {"name": "Dazzling Light 1", "target": "global", "chance": 1.0, "torch_delta": 6},
            "MAA Guard 1": {"name": "MAA Guard 1", "target": "target", "chance": 1.0, "guard": True, "swap_source_and_target": False},
            "Antiq ProtectMe Guard": {"name": "Antiq ProtectMe Guard", "target": "target", "chance": 1.0, "guard": True, "swap_source_and_target": True},
            "Hwy Riposte 1": {"name": "Hwy Riposte 1", "target": "performer", "chance": 1.0, "riposte": True},
            "Stress 2": {"name": "Stress 2", "target": "target", "chance": 1.0, "stress_amount": 15.0},
            "Blight 3": {"name": "Blight 3", "target": "target", "chance": 1.2, "dot_poison": 4},
        },
        "trinkets": {
            "speed_stone": {"id": "speed_stone", "rarity": "very_common", "price": 5000, "buffs": ["TRINKET_SPD_B1"]},
            "blight_charm": {"id": "blight_charm", "rarity": "very_common", "price": 5000, "buffs": ["TRINKET_BLIGHTRESIST_B1", "TRINKET_DEF_D1"]},
            "blight_amulet": {"id": "blight_amulet", "rarity": "uncommon", "price": 7500, "buffs": ["TRINKET_BLIGHTSKILL_B1", "TRINKET_BLIGHTRESIST_B1", "TRINKET_BLEEDRESIST_D2"]},
            "stun_amulet": {"id": "stun_amulet", "rarity": "uncommon", "price": 7500, "buffs": ["TRINKET_STUNSKILL_B1"]},
            "focus_ring": {"id": "focus_ring", "rarity": "very_rare", "price": 15000, "buffs": ["TRINKET_focus_ring_ACC_BUFF", "TRINKET_focus_ring_CRIT_BUFF", "TRINKET_DEF_D3"]},
            "blasphemous_vial": {"id": "blasphemous_vial", "rarity": "very_rare", "price": 15000, "hero_class_requirements": ["plague_doctor"], "buffs": ["TRINKET_rangedonly_ACC_B2", "TRINKET_STUNSKILL_B2", "TRINKET_BLIGHTSKILL_B1", "TRINKET_blasphemous_vial_STRESS_D1"]},
            "dd_trinket": {"id": "dd_trinket", "rarity": "darkest_dungeon", "price": 0, "buffs": ["dd_talisman_stress_buff", "dd_talisman_dmg_buff"]},
            "fasting_seal": {"id": "fasting_seal", "rarity": "rare", "price": 10000, "buffs": ["TRINKET_fasting_seal_EATSASZERO"]},
            "exotic_charm": {"id": "exotic_charm", "rarity": "rare", "price": 10000, "buffs": ["EXOTIC_BUFF", "AFFLICTED_ONLY"]},
        },
        "quirks": {
            "natural_swing": {"id": "natural_swing", "is_positive": True, "buffs": ["ACC5"]},
            "unholy_slayer": {"id": "unholy_slayer", "is_positive": True, "buffs": ["UNHOLY_SLAYER_ACC"]},
            "kleptomaniac": {"id": "kleptomaniac", "is_positive": False, "curio_tag": "All", "curio_tag_chance": 0.4, "keep_loot": True, "buffs": []},
            "ruins_phobe": {"id": "ruins_phobe", "is_positive": False, "buffs": ["RUINS_STRESS"]},
            "tapeworm": {"id": "tapeworm", "is_positive": False, "is_disease": True, "buffs": ["TRINKET_EATSASTWO"]},
            "stress_eater": {"id": "stress_eater", "is_positive": False, "buffs": ["QUIRK_stress_above_EATING_D"]},
            "stress_faster": {"id": "stress_faster", "is_positive": True, "buffs": ["QUIRK_stress_above_EATING_B"]},
        },
        "heroes": {
            "crusader": {
                "id": "crusader",
                "resistances": {"stun": 0.4, "poison": 0.3, "bleed": 0.3, "disease": 0.3, "move_resist": 0.4, "debuff": 0.3, "death_blow": 0.67, "trap": 0.1},
                "weapons": [{"rank": 0, "dmg_min": 6, "dmg_max": 12, "crit": 0.03, "spd": 1}],
                "armours": [{"rank": 0, "def": 0.05, "prot": 0.0, "hp": 33, "spd": 0}],
                "combat_skills": {
                    "smite": [{"id": "smite", "level": 0, "atk": 0.85, "dmg_mod": 0.0, "crit_mod": 0.0, "launch_ranks": [1, 2], "target_spec": "12"}],
                    "stunning_blow": [{"id": "stunning_blow", "level": 0, "atk": 0.90, "dmg_mod": -0.5, "crit_mod": 0.0, "launch_ranks": [1, 2], "target_spec": "12", "effects": ["Stun 1"]}],
                    "zealous_accusation": [{"id": "zealous_accusation", "level": 0, "atk": 0.85, "dmg_mod": -0.4, "crit_mod": -0.04, "launch_ranks": [1, 2], "target_spec": "~12"}],
                    "inspiring_cry": [{"id": "inspiring_cry", "level": 0, "heal_min": 1, "heal_max": 1, "is_crit_valid": False, "launch_ranks": [1, 2, 3, 4], "target_spec": "@1234", "effects": ["Crusader HealStress 1", "Crusader Light 1"]}],
                    "holy_lance": [{"id": "holy_lance", "level": 0, "atk": 0.85, "dmg_mod": 0.0, "crit_mod": 0.065, "launch_ranks": [3, 4], "target_spec": "234"}],
                },
            },
            "plague_doctor": {
                "id": "plague_doctor",
                "resistances": {"stun": 0.2, "poison": 0.6, "bleed": 0.2, "disease": 0.5, "move_resist": 0.2, "debuff": 0.3, "death_blow": 0.67, "trap": 0.2},
                "weapons": [{"rank": 0, "dmg_min": 4, "dmg_max": 7, "crit": 0.02, "spd": 7}],
                "armours": [{"rank": 0, "def": 0.05, "prot": 0.0, "hp": 22, "spd": 0}],
                "combat_skills": {
                    "blinding_gas": [{"id": "blinding_gas", "level": 0, "atk": 0.95, "dmg_mod": -1.0, "crit_mod": 0.0, "is_crit_valid": False, "launch_ranks": [3, 4], "target_spec": "~34", "effects": ["PD Stun 1"]}],
                    "plague_grenade": [{"id": "plague_grenade", "level": 0, "atk": 0.95, "dmg_mod": -0.9, "crit_mod": 0.0, "launch_ranks": [3, 4], "target_spec": "~34", "effects": ["PD Blight 1"]}],
                    "noxious_blast": [{"id": "noxious_blast", "level": 0, "atk": 0.95, "dmg_mod": -0.8, "crit_mod": 0.02, "launch_ranks": [2, 3, 4], "target_spec": "12", "effects": ["PD Blight 1"]}],
                    "battlefield_medicine": [{"id": "battlefield_medicine", "level": 0, "heal_min": 1, "heal_max": 1, "is_crit_valid": False, "launch_ranks": [3, 4], "target_spec": "@1234", "effects": ["Cure"]}],
                },
            },
            "vestal": {
                "id": "vestal",
                "resistances": {"stun": 0.3, "poison": 0.3, "bleed": 0.3, "disease": 0.3, "move_resist": 0.3, "debuff": 0.3, "death_blow": 0.67, "trap": 0.1},
                "weapons": [{"rank": 0, "dmg_min": 4, "dmg_max": 8, "crit": 0.02, "spd": 4}],
                "armours": [{"rank": 0, "def": 0.05, "prot": 0.0, "hp": 24, "spd": 0}],
                "combat_skills": {
                    "divine_grace": [{"id": "divine_grace", "level": 0, "heal_min": 4, "heal_max": 5, "is_crit_valid": False, "launch_ranks": [3, 4], "target_spec": "@1234"}],
                    "gods_comfort": [{"id": "gods_comfort", "level": 0, "heal_min": 1, "heal_max": 3, "is_crit_valid": False, "launch_ranks": [2, 3, 4], "target_spec": "@~1234"}],
                    "dazzling_light": [{"id": "dazzling_light", "level": 0, "atk": 0.90, "dmg_mod": -0.75, "crit_mod": 0.05, "launch_ranks": [2, 3, 4], "target_spec": "123", "effects": ["Stun 1", "Dazzling Light 1"]}],
                    "judgement": [{"id": "judgement", "level": 0, "atk": 0.85, "dmg_mod": -0.25, "crit_mod": 0.05, "launch_ranks": [3, 4], "target_spec": "1234"}],
                },
            },
            "highwayman": {
                "id": "highwayman",
                "resistances": {"stun": 0.3, "poison": 0.3, "bleed": 0.3, "disease": 0.3, "move_resist": 0.3, "debuff": 0.3, "death_blow": 0.67, "trap": 0.4},
                "weapons": [{"rank": 0, "dmg_min": 5, "dmg_max": 10, "crit": 0.05, "spd": 5}],
                "armours": [{"rank": 0, "def": 0.10, "prot": 0.0, "hp": 23, "spd": 0}],
                "combat_skills": {
                    "wicked_slice": [{"id": "wicked_slice", "level": 0, "atk": 0.85, "dmg_mod": 0.15, "crit_mod": 0.05, "launch_ranks": [1, 2, 3], "target_spec": "12"}],
                    "pistol_shot": [{"id": "pistol_shot", "level": 0, "atk": 0.85, "dmg_mod": -0.15, "crit_mod": 0.075, "launch_ranks": [2, 3, 4], "target_spec": "234"}],
                    "duelist_advance": [{"id": "duelist_advance", "level": 0, "atk": 0.90, "dmg_mod": -0.20, "crit_mod": 0.05, "launch_ranks": [2, 3, 4], "target_spec": "123", "move_forward": 1, "effects": ["Hwy Riposte 1"]}],
                    "grape_shot_blast": [{"id": "grape_shot_blast", "level": 0, "atk": 0.75, "dmg_mod": -0.50, "crit_mod": -0.09, "launch_ranks": [2, 3], "target_spec": "~123"}],
                    "opened_vein": [{"id": "opened_vein", "level": 0, "atk": 0.95, "dmg_mod": -0.15, "crit_mod": 0.0, "launch_ranks": [1, 2, 3], "target_spec": "12", "effects": ["Bleed 1"]}],
                },
            },
            "man_at_arms": {
                "id": "man_at_arms",
                "resistances": {"stun": 0.4, "poison": 0.3, "bleed": 0.4, "disease": 0.3, "move_resist": 0.4, "debuff": 0.3, "death_blow": 0.67, "trap": 0.1},
                "weapons": [{"rank": 0, "dmg_min": 5, "dmg_max": 9, "crit": 0.02, "spd": 3}],
                "armours": [{"rank": 0, "def": 0.05, "prot": 0.0, "hp": 31, "spd": 0}],
                "combat_skills": {
                    "crush": [{"id": "crush", "level": 0, "atk": 0.85, "dmg_mod": 0.0, "crit_mod": 0.05, "launch_ranks": [1, 2], "target_spec": "123"}],
                    "rampart": [{"id": "rampart", "level": 0, "atk": 0.90, "dmg_mod": -0.6, "crit_mod": 0.05, "launch_ranks": [1, 2, 3], "target_spec": "12", "effects": ["Stun 1"]}],
                    "defender": [{"id": "defender", "level": 0, "atk": 0.0, "dmg_mod": 0.0, "is_crit_valid": False, "launch_ranks": [1, 2, 3, 4], "target_spec": "@1234", "effects": ["MAA Guard 1"]}],
                    "bolster": [{"id": "bolster", "level": 0, "atk": 0.0, "dmg_mod": 0.0, "is_crit_valid": False, "launch_ranks": [1, 2, 3, 4], "target_spec": "@~1234"}],
                },
            },
            "grave_robber": {
                "id": "grave_robber",
                "resistances": {"stun": 0.2, "poison": 0.5, "bleed": 0.3, "disease": 0.3, "move_resist": 0.2, "debuff": 0.3, "death_blow": 0.67, "trap": 0.5},
                "weapons": [{"rank": 0, "dmg_min": 4, "dmg_max": 8, "crit": 0.06, "spd": 8}],
                "armours": [{"rank": 0, "def": 0.10, "prot": 0.0, "hp": 20, "spd": 0}],
                "combat_skills": {
                    "thrown_dagger": [{"id": "thrown_dagger", "level": 0, "atk": 0.90, "dmg_mod": -0.1, "crit_mod": 0.08, "launch_ranks": [2, 3, 4], "target_spec": "234"}],
                    "pick": [{"id": "pick", "level": 0, "atk": 0.90, "dmg_mod": -0.15, "crit_mod": 0.01, "ignore_protection": True, "launch_ranks": [1, 2, 3], "target_spec": "12"}],
                    "lunge": [{"id": "lunge", "level": 0, "atk": 0.95, "dmg_mod": 0.4, "crit_mod": 0.08, "launch_ranks": [3, 4], "target_spec": "123"}],
                    "poison_dart": [{"id": "poison_dart", "level": 0, "atk": 0.95, "dmg_mod": -0.6, "crit_mod": 0.05, "launch_ranks": [2, 3, 4], "target_spec": "1234", "effects": ["PD Blight 1"]}],
                },
            },
            "antiquarian": {
                "id": "antiquarian",
                "resistances": {"stun": 0.2, "poison": 0.2, "bleed": 0.2, "disease": 0.2, "move_resist": 0.2, "debuff": 0.2, "death_blow": 0.67, "trap": 0.1},
                "weapons": [{"rank": 0, "dmg_min": 3, "dmg_max": 5, "crit": 0.01, "spd": 5}],
                "armours": [{"rank": 0, "def": 0.10, "prot": 0.0, "hp": 17, "spd": 0}],
                "combat_skills": {
                    "protect_me": [{"id": "protect_me", "level": 0, "atk": 0.0, "dmg_mod": 0.0, "is_crit_valid": False, "launch_ranks": [1, 2, 3, 4], "target_spec": "@1234", "effects": ["Antiq ProtectMe Guard"]}],
                    "festering_vapours": [{"id": "festering_vapours", "level": 0, "atk": 0.90, "dmg_mod": -0.75, "crit_mod": 0.0, "launch_ranks": [2, 3, 4], "target_spec": "1234", "effects": ["PD Blight 1"]}],
                },
            },
        },
        "monsters": {
            "skeleton_courtier_A": {
                "id": "skeleton_courtier_A", "base_class": "skeleton_courtier", "size": 1,
                "enemy_types": ["unholy"], "hp": 10, "def": 0.125, "prot": 0.0, "spd": 8,
                "resistances": {"stun": 0.10, "poison": 0.10, "bleed": 2.00},
                "skills": [
                    {"id": "tempting_goblet", "atk": 0.925, "dmg_min": 2, "dmg_max": 4, "crit": 0.0, "launch_ranks": [2, 3, 4], "target_spec": "1234", "effects": ["Stress 2"]},
                    {"id": "dagger_jab", "atk": 0.625, "dmg_min": 2, "dmg_max": 4, "crit": 0.06, "launch_ranks": [1, 2], "target_spec": "12", "effects": []},
                ],
            },
            "crone_B": {
                "id": "crone_B", "base_class": "crone", "size": 1,
                "enemy_types": ["human"], "hp": 18, "def": 0.25, "prot": 0.0, "spd": 9,
                "resistances": {"stun": 0.50, "poison": 0.45, "bleed": 0.45},
                "skills": [
                    {"id": "fetid_censer", "atk": 0.8875, "dmg_min": 2, "dmg_max": 3, "crit": 0.12, "launch_ranks": [1, 2, 3, 4], "target_spec": "~12", "effects": ["Stress 2", "Blight 3"]},
                ],
            },
            "fungal_artillery_B": {
                "id": "fungal_artillery_B", "base_class": "fungal_artillery", "size": 1,
                "enemy_types": ["eldritch"], "hp": 20, "def": 0.15, "prot": 0.0, "spd": 3,
                "resistances": {"stun": 0.45, "poison": 0.65, "bleed": 0.45},
                "skills": [
                    {"id": "artillery_blight", "atk": 1.0375, "dmg_min": 2, "dmg_max": 2, "crit": 0.12, "launch_ranks": [1, 2, 3, 4], "target_spec": "~34", "effects": ["Blight 3", "Stress 2"]},
                ],
            },
        },
        "camping_skills": {
            "bandits_sense": {"id": "bandits_sense", "cost": 4, "prevents_ambush": True, "hero_classes": ["highwayman"]},
            "zealous_vigil": {"id": "zealous_vigil", "cost": 4, "prevents_ambush": True, "hero_classes": ["crusader"]},
            "sanctuary": {"id": "sanctuary", "cost": 3, "prevents_ambush": True, "hero_classes": ["vestal"]},
            "encourage": {"id": "encourage", "cost": 2, "prevents_ambush": False, "hero_classes": []},
        },
        "curios": {
            "alchemy_table": {
                "id": "alchemy_table", "display_name": "Alchemy Table", "region": "crypts",
                "barehand_outcomes": [{"result_type": "Effect", "chance": 0.50}],
                "item_interactions": [{"item_id": "medicinal_herbs", "result_type": "Loot", "notes": "2 draws"}],
            },
            "stack_of_books": {
                "id": "stack_of_books", "display_name": "Stack of Books", "region": "crypts",
                "barehand_outcomes": [{"result_type": "Effect", "chance": 0.55}],
                "item_interactions": [{"item_id": "torch", "result_type": "Effect", "notes": "+100 stress"}],
            },
            "suit_of_armor": {
                "id": "suit_of_armor", "display_name": "Suit of Armor", "region": "crypts",
                "barehand_outcomes": [{"result_type": "Loot", "chance": 0.75}],
                "item_interactions": [],
            },
        },
        "supplies": {
            "provision": {"id": "provision", "item_type": "provision", "base_stack_limit": 12, "purchase_gold_value": 75, "sell_gold_value": 5},
            "torch": {"id": "torch", "item_type": "supply", "base_stack_limit": 8, "purchase_gold_value": 75, "sell_gold_value": 5},
            "shovel": {"id": "shovel", "item_type": "supply", "base_stack_limit": 4, "purchase_gold_value": 250, "sell_gold_value": 25},
            "bandage": {"id": "bandage", "item_type": "supply", "base_stack_limit": 6, "purchase_gold_value": 150, "sell_gold_value": 15},
            "antivenom": {"id": "antivenom", "item_type": "supply", "base_stack_limit": 6, "purchase_gold_value": 150, "sell_gold_value": 15},
            "medicinal_herbs": {"id": "medicinal_herbs", "item_type": "supply", "base_stack_limit": 6, "purchase_gold_value": 200, "sell_gold_value": 20},
            "skeleton_key": {"id": "skeleton_key", "item_type": "supply", "base_stack_limit": 6, "purchase_gold_value": 200, "sell_gold_value": 20},
            "holy_water": {"id": "holy_water", "item_type": "supply", "base_stack_limit": 6, "purchase_gold_value": 150, "sell_gold_value": 15},
            "firewood": {"id": "firewood", "item_type": "supply", "base_stack_limit": 1, "purchase_gold_value": 0, "sell_gold_value": 0},
            "dog_treats": {"id": "dog_treats", "item_type": "supply", "base_stack_limit": 2, "purchase_gold_value": 0, "sell_gold_value": 0},
        },
        "provisions": {
            "starting_by_length": [
                [],
                [],
                [{"item_type": "supply", "id": "firewood", "amount": 1}],
                [{"item_type": "supply", "id": "firewood", "amount": 2}],
                [{"item_type": "supply", "id": "firewood", "amount": 4}],
            ],
            "hero_class_starting_items": {
                "crusader": [{"item_type": "supply", "id": "holy_water", "amount": 1}],
                "plague_doctor": [{"item_type": "supply", "id": "antivenom", "amount": 1}],
                "grave_robber": [{"item_type": "supply", "id": "shovel", "amount": 1}],
                "arbalest": [{"item_type": "supply", "id": "bandage", "amount": 1}],
            },
        },
        "buildings": {
            "stage_coach": {"id": "stage_coach", "required_quests_finished": 0, "required_highest_dungeon_level": 0},
            "abbey": {"id": "abbey", "required_quests_finished": 2, "required_highest_dungeon_level": 0},
            "tavern": {"id": "tavern", "required_quests_finished": 2, "required_highest_dungeon_level": 0},
            "guild": {"id": "guild", "required_quests_finished": 3, "required_highest_dungeon_level": 0},
            "blacksmith": {"id": "blacksmith", "required_quests_finished": 3, "required_highest_dungeon_level": 0},
            "sanitarium": {"id": "sanitarium", "required_quests_finished": 4, "required_highest_dungeon_level": 0},
        },
        "building_upgrades": {
            "stage_coach.numrecruits": {"id": "stage_coach.numrecruits", "tiers": [{"code": "a", "costs": {"deed": 3, "crest": 4}}, {"code": "b", "costs": {"deed": 8, "crest": 10}}]},
            "stage_coach.rostersize": {"id": "stage_coach.rostersize", "tiers": [{"code": "a", "costs": {"deed": 2, "crest": 4}}]},
            "guild.skill_levels": {"id": "guild.skill_levels", "tiers": [{"code": "a", "costs": {"portrait": 4, "crest": 6}}]},
            "blacksmith.weapon": {"id": "blacksmith.weapon", "tiers": [{"code": "a", "costs": {"deed": 4, "crest": 6}}]},
        },
        "localization_zh": {
            "hero_class_name_crusader": ["十字军"],
            "hero_class_name_plague_doctor": ["瘟疫医生"],
            "hero_class_name_vestal": ["修女"],
            "hero_class_name_highwayman": ["强盗"],
            "hero_class_name_man_at_arms": ["老兵"],
            "hero_class_name_grave_robber": ["盗墓贼"],
            "hero_class_name_antiquarian": ["古董商"],
            "str_inventory_title_trinketspeed_stone": ["速度石"],
            "str_inventory_title_trinketblight_charm": ["枯萎护符"],
            "str_inventory_title_trinketblight_amulet": ["枯萎护身符"],
            "str_inventory_title_trinketfocus_ring": ["专注指环"],
            "str_inventory_title_trinketblasphemous_vial": ["亵渎魔药瓶"],
            "str_inventory_title_trinketdd_trinket": ["火焰护符"],
            "str_inventory_title_trinketexotic_charm": ["异界护符"],
            "str_quirk_name_kleptomaniac": ["盗窃癖"],
            "str_quirk_description_kleptomaniac": ["总是偷走奇物里的战利品"],
            "str_quirk_name_natural_swing": ["天生摇摆"],
            "str_quirk_name_ruins_phobe": ["遗迹恐惧"],
            "str_monstername_skeleton_courtier_A": ["骸骨官僚"],
            "str_curio_title_alchemy_table": ["炼金台"],
            "str_curio_title_stack_of_books": ["书堆"],
            "str_curio_title_suit_of_armor": ["盔甲架"],
            "dungeon_name_crypts": ["遗迹"],
            "dungeon_name_weald": ["荒野"],
            "dungeon_name_warrens": ["兽窟"],
            "dungeon_name_cove": ["海湾"],
            "town_name_abbey": ["教堂"],
            "town_name_tavern": ["酒馆"],
            "town_name_guild": ["公会"],
            "town_name_blacksmith": ["铁匠铺"],
            "town_name_sanitarium": ["疗养院"],
        },
    }


@pytest.fixture()
def sample_gamedata_path(tmp_path: Path) -> Path:
    path = tmp_path / "gamedata.json"
    path.write_text(json.dumps(make_sample_gamedata_dict(), ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture()
def sample_gamedata() -> GameData:
    return GameData.model_validate(make_sample_gamedata_dict())


def make_week3_high_stress_request(gamedata_path: str) -> dict[str, Any]:
    """Realistic Week 3 high-stress save scenario matching docs/CONTRACT.md (real DD1 IDs)."""
    return {
        "schema_version": 2,
        "seed": 123456789,
        "risk_mode": "balanced",
        "gamedata_path": gamedata_path,
        "snapshot": {
            "estate_name": "极暗",
            "game_mode": "base",
            "week": 3,
            "in_raid": False,
            "total_quests_finished": 2,
            "enabled_dlcs": ["musketeer"],
            "installed_dlcs": ["musketeer"],
            "wallet": {"gold": 11065, "bust": 10, "portrait": 10, "deed": 10, "crest": 24},
            "dungeon_levels": {"crypts": 1, "weald": 0, "warrens": 0, "cove": 0},
            "buildings": [
                {"id": "stage_coach", "name_zh": "驿站马车", "unlocked": True, "upgrades": {"numrecruits": 0, "rostersize": 0}},
                {"id": "abbey", "name_zh": "教堂", "unlocked": True, "upgrades": {}},
                {"id": "tavern", "name_zh": "酒馆", "unlocked": True, "upgrades": {}},
                {"id": "guild", "name_zh": "公会", "unlocked": False, "upgrades": {}},
                {"id": "blacksmith", "name_zh": "铁匠铺", "unlocked": False, "upgrades": {}},
                {"id": "sanitarium", "name_zh": "疗养院", "unlocked": False, "upgrades": {}},
            ],
            "roster": [
                {
                    "guid": 1, "name": "Reynauld", "hero_class": "crusader", "class_name_zh": "十字军",
                    "resolve_level": 1, "resolve_xp": 4, "xp_to_next": 2, "status": "available",
                    "hp": 33.0, "base_max_hp": 33.0, "max_hp": 33.0, "stress": 84.0, "weapon_rank": 0, "armour_rank": 0,
                    "unlocked_combat_skills": ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"],
                    "selected_combat_skills": ["smite", "stunning_blow", "zealous_accusation", "inspiring_cry"],
                    "unlocked_camping_skills": ["zealous_vigil", "encourage"],
                    "trinkets": [],
                    "quirks": [{"id": "kleptomaniac", "name_zh": "盗窃癖", "is_positive": False}],
                },
                {
                    "guid": 2, "name": "Dismas", "hero_class": "highwayman", "class_name_zh": "强盗",
                    "resolve_level": 1, "resolve_xp": 4, "xp_to_next": 2, "status": "available",
                    "hp": 23.0, "base_max_hp": 23.0, "max_hp": 23.0, "stress": 78.0, "weapon_rank": 0, "armour_rank": 0,
                    "unlocked_combat_skills": ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
                    "selected_combat_skills": ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
                    "unlocked_camping_skills": ["bandits_sense"],
                    "trinkets": [],
                    "quirks": [],
                },
                {
                    "guid": 7, "name": "昆切尔布斯", "hero_class": "plague_doctor", "class_name_zh": "瘟疫医生",
                    "resolve_level": 0, "resolve_xp": 0, "xp_to_next": 2, "status": "available",
                    "hp": 22.0, "base_max_hp": 22.0, "max_hp": 22.0, "stress": 12.0, "weapon_rank": 0, "armour_rank": 0,
                    "unlocked_combat_skills": ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"],
                    "selected_combat_skills": ["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"],
                    "trinkets": [],
                    "quirks": [],
                },
                {
                    "guid": 8, "name": "莫尼特", "hero_class": "vestal", "class_name_zh": "修女",
                    "resolve_level": 1, "resolve_xp": 2, "xp_to_next": 4, "status": "available",
                    "hp": 24.0, "base_max_hp": 24.0, "max_hp": 24.0, "stress": 91.0, "weapon_rank": 0, "armour_rank": 0,
                    "unlocked_combat_skills": ["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
                    "selected_combat_skills": ["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
                    "trinkets": [],
                    "quirks": [{"id": "ruins_phobe", "name_zh": "遗迹恐惧", "is_positive": False}],
                },
                {
                    "guid": 9, "name": "休息中修女", "hero_class": "vestal", "class_name_zh": "修女",
                    "resolve_level": 1, "status": "staffed", "building_name": "abbey",
                    "hp": 24.0, "base_max_hp": 24.0, "max_hp": 24.0, "stress": 60.0,
                    "unlocked_combat_skills": ["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
                },
            ],
            "stage_coach_recruits": [
                {
                    "guid": 13, "name": "帕米拉", "hero_class": "highwayman", "class_name_zh": "强盗",
                    "resolve_level": 0, "status": "available", "hp": 23.0, "base_max_hp": 23.0, "max_hp": 23.0, "stress": 0.0,
                    "unlocked_combat_skills": ["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"],
                    "unlocked_camping_skills": ["bandits_sense"],
                    "quirks": [{"id": "natural_swing", "name_zh": "天生摇摆", "is_positive": True}],
                },
                {
                    "guid": 14, "name": "老兵巴里斯坦", "hero_class": "man_at_arms", "class_name_zh": "老兵",
                    "resolve_level": 0, "status": "available", "hp": 31.0, "base_max_hp": 31.0, "max_hp": 31.0, "stress": 0.0,
                    "unlocked_combat_skills": ["crush", "rampart", "defender", "bolster"],
                    "quirks": [],
                },
                {
                    "guid": 15, "name": "圣洁修女", "hero_class": "vestal", "class_name_zh": "修女",
                    "resolve_level": 0, "status": "available", "hp": 24.0, "base_max_hp": 24.0, "max_hp": 24.0, "stress": 0.0,
                    "unlocked_combat_skills": ["divine_grace", "gods_comfort", "dazzling_light", "judgement"],
                    "unlocked_camping_skills": ["sanctuary"],
                    "quirks": [],
                },
            ],
            "trinket_storage": [
                {"id": "blight_amulet", "name_zh": "枯萎护身符", "rarity": "uncommon", "count": 1},
                {"id": "speed_stone", "name_zh": "速度石", "rarity": "very_common", "count": 1},
            ],
            "quests": [
                {
                    "index": 1, "id": "generated_0", "is_plot_quest": False,
                    "dungeon": "crypts", "dungeon_name_zh": "遗迹", "quest_type": "cleanse",
                    "difficulty": 1, "length": 1, "goal_ids": ["battle_all_rooms"], "resolve_xp": 2,
                    "rewards": {"gold": 4500, "heirlooms": {"deed": 3}, "trinkets": ["speed_stone"]},
                },
                {
                    "index": 2, "id": "generated_1", "is_plot_quest": False,
                    "dungeon": "weald", "dungeon_name_zh": "荒野", "quest_type": "explore",
                    "difficulty": 1, "length": 2, "goal_ids": ["explore_90"], "resolve_xp": 3,
                    "rewards": {"gold": 6000, "heirlooms": {"portrait": 3, "crest": 4}, "trinkets": ["focus_ring"]},
                },
                {
                    "index": 3, "id": "generated_2", "is_plot_quest": False,
                    "dungeon": "warrens", "dungeon_name_zh": "兽窟", "quest_type": "cleanse",
                    "difficulty": 1, "length": 1, "goal_ids": ["battle_all_rooms"], "resolve_xp": 2,
                    "rewards": {"gold": 3500, "heirlooms": {"bust": 2}, "trinkets": []},
                },
                {
                    "index": 4, "id": "generated_3", "is_plot_quest": False,
                    "dungeon": "cove", "dungeon_name_zh": "海湾", "quest_type": "explore",
                    "difficulty": 1, "length": 1, "goal_ids": ["explore_90"], "resolve_xp": 2,
                    "rewards": {"gold": 4000, "heirlooms": {"crest": 8}, "trinkets": ["stun_amulet"]},
                },
            ],
        },
        "history": [
            {"week": 2, "gold": 7120, "heirlooms": {"bust": 10, "portrait": 10, "deed": 10, "crest": 20}, "roster_count": 4, "avg_stress": 13.5, "deaths": 0},
        ],
    }
