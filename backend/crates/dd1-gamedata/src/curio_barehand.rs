use dd1_model::{CurioOutcome, CurioResultEntry, EffectDef, QuirkDef};
use std::collections::BTreeMap;

const BAREHAND_HIGH_NEG_THRESHOLD: f64 = 0.40;
const BAREHAND_HIGH_DISEASE_THRESHOLD: f64 = 0.25;
const BAREHAND_LOW_POS_THRESHOLD: f64 = 0.15;
const PROB_EPS: f64 = 1e-6;

struct BarehandStats {
    pos_prob: f64,
    neg_prob: f64,
    disease_prob: f64,
    risks: Vec<&'static str>,
}

/// Classify barehand curio outcomes into `(risk_level, summary_zh, optional_warning)`.
pub(crate) fn evaluate_barehand(
    outcomes: &[CurioOutcome],
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
) -> (String, String, Option<String>) {
    if outcomes.is_empty()
        || outcomes
            .iter()
            .all(|o| o.result_type.eq_ignore_ascii_case("Nothing"))
    {
        return ("none".to_owned(), "徒手无任何效果".to_owned(), None);
    }

    let stats = tally_barehand_probs(outcomes, effects, quirks);
    if stats.neg_prob <= PROB_EPS {
        return (
            "safe".to_owned(),
            format!("徒手安全（正面收益概率 {:.0}%）", stats.pos_prob * 100.0),
            None,
        );
    }

    let risk_list = stats.risks.join("/");
    let high_neg = stats.neg_prob + PROB_EPS >= BAREHAND_HIGH_NEG_THRESHOLD;
    let high_disease = stats.disease_prob + PROB_EPS >= BAREHAND_HIGH_DISEASE_THRESHOLD;
    let low_pos = stats.pos_prob <= BAREHAND_LOW_POS_THRESHOLD;

    if high_neg || high_disease || low_pos {
        let msg = if high_disease && !high_neg {
            format!(
                "徒手高危（染病概率 {:.0}%：{risk_list}）",
                stats.disease_prob * 100.0
            )
        } else {
            format!(
                "徒手高危（负面概率 {:.0}%：{risk_list}）",
                stats.neg_prob * 100.0
            )
        };
        return ("high".to_owned(), msg.clone(), Some(msg));
    }

    (
        "mixed".to_owned(),
        format!(
            "徒手喜忧参半（正面 {:.0}% / 负面 {:.0}%：{risk_list}）",
            stats.pos_prob * 100.0,
            stats.neg_prob * 100.0
        ),
        None,
    )
}

fn tally_barehand_probs(
    outcomes: &[CurioOutcome],
    effects: &BTreeMap<String, EffectDef>,
    quirks: &BTreeMap<String, QuirkDef>,
) -> BarehandStats {
    let mut pos_prob = 0.0;
    let mut neg_prob = 0.0;
    let mut disease_prob = 0.0;
    let mut risks: Vec<&'static str> = Vec::new();

    for outcome in outcomes {
        match outcome.result_type.as_str() {
            "Loot" | "Scouting" | "Purge" => pos_prob += outcome.chance,
            "Disease" => {
                neg_prob += outcome.chance;
                disease_prob += outcome.chance;
                push_unique(&mut risks, "疾病");
            }
            "Quirk" => {
                let (pf, nf) = quirk_outcome_split(&outcome.results, quirks);
                pos_prob += outcome.chance * pf;
                neg_prob += outcome.chance * nf;
                if nf > 0.0 {
                    push_unique(&mut risks, "负面怪癖");
                }
            }
            "Effect" => {
                let (pf, nf, df) = effect_outcome_split(&outcome.results, effects);
                pos_prob += outcome.chance * pf;
                neg_prob += outcome.chance * nf;
                disease_prob += outcome.chance * df;
                if df > 0.0 {
                    push_unique(&mut risks, "疾病");
                }
                if nf > df {
                    push_unique(&mut risks, "陷阱/压力/异常");
                }
            }
            _ => {}
        }
    }
    BarehandStats {
        pos_prob,
        neg_prob,
        disease_prob,
        risks,
    }
}

fn quirk_outcome_split(
    results: &[CurioResultEntry],
    quirks: &BTreeMap<String, QuirkDef>,
) -> (f64, f64) {
    let total: f64 = results.iter().map(|r| r.weight_or_draws).sum();
    if total <= 0.0 {
        return (0.0, 1.0);
    }
    let (mut pos, mut neg) = (0.0, 0.0);
    for r in results {
        let lower = r.value.to_ascii_lowercase();
        let is_positive = if lower == "positive" {
            true
        } else if lower == "negative" {
            false
        } else if let Some(q) = quirks.get(&r.value) {
            q.is_positive
        } else {
            !lower.contains("phobia") && !lower.contains("mania") && !lower.contains("fear")
        };
        if is_positive {
            pos += r.weight_or_draws;
        } else {
            neg += r.weight_or_draws;
        }
    }
    (pos / total, neg / total)
}

fn effect_outcome_split(
    results: &[CurioResultEntry],
    effects: &BTreeMap<String, EffectDef>,
) -> (f64, f64, f64) {
    let total: f64 = results.iter().map(|r| r.weight_or_draws).sum();
    if total <= 0.0 {
        return (0.0, 1.0, 0.0);
    }
    let (mut pos, mut neg, mut disease) = (0.0, 0.0, 0.0);
    for r in results {
        let is_disease = effects.get(&r.value).is_some_and(|e| e.disease.is_some());
        if is_disease {
            neg += r.weight_or_draws;
            disease += r.weight_or_draws;
        } else if is_negative_effect(&r.value, effects) {
            neg += r.weight_or_draws;
        } else {
            pos += r.weight_or_draws;
        }
    }
    (pos / total, neg / total, disease / total)
}

fn is_negative_effect(name: &str, effects: &BTreeMap<String, EffectDef>) -> bool {
    if let Some(eff) = effects.get(name) {
        if eff.curio_result_type.as_deref() == Some("negative") || eff.disease.is_some() {
            return true;
        }
        return eff.stress_amount.is_some_and(|s| s > 0.0)
            || eff.dot_bleed.is_some_and(|d| d > 0)
            || eff.dot_poison.is_some_and(|d| d > 0)
            || eff.torch_delta.is_some_and(|d| d < 0);
    }
    let lower = name.to_ascii_lowercase();
    lower.contains("stress")
        || lower.contains("bleed")
        || lower.contains("blight")
        || lower.contains("darkness")
        || lower.contains("debuff")
        || lower.contains("curse")
}

fn push_unique(list: &mut Vec<&'static str>, item: &'static str) {
    if !list.contains(&item) {
        list.push(item);
    }
}
