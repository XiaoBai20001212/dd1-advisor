import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { after, before, describe, it } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const WEB_ROOT = path.resolve(new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));
const REPO_ROOT = path.resolve(WEB_ROOT, '..');
const SRC_ROOT = path.join(WEB_ROOT, 'src');
const GAMEDATA_CALC_PATH = path.join(REPO_ROOT, 'data', 'gamedata_calc.json');

let vite;
let formatMod;
let formatLabelsMod;
let digestMod;
let userPrefsMod;
let rosterTableMod;
let hamletInfraMod;
let planningTabMod;
let realGamedata;

function walkFiles(dir, exts) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkFiles(full, exts));
    else if (exts.some((ext) => entry.name.endsWith(ext))) out.push(full);
  }
  return out.sort();
}

function createMemoryStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
    dump: () => Object.fromEntries(store.entries()),
  };
}

function withMockBrowser({ storage, throwOnGet = false } = {}, fn) {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const metaAttrs = { content: 'light' };
  const docMock = {
    documentElement: { dataset: {} },
    querySelector: (sel) => (
      sel === 'meta[name="color-scheme"]'
        ? { setAttribute: (k, v) => { metaAttrs[k] = v; }, getAttribute: (k) => metaAttrs[k] }
        : null
    ),
  };
  const lsMock = throwOnGet
    ? { getItem: () => { throw new Error('SecurityError'); }, setItem: () => { throw new Error('QuotaExceeded'); } }
    : (storage ?? createMemoryStorage());

  globalThis.window = {
    localStorage: lsMock,
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  globalThis.document = docMock;
  try {
    return fn({ docMock, metaAttrs, lsMock });
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
}

before(async () => {
  realGamedata = JSON.parse(fs.readFileSync(GAMEDATA_CALC_PATH, 'utf8'));
  vite = await createServer({
    root: WEB_ROOT,
    logLevel: 'silent',
    server: { middlewareMode: true },
    appType: 'custom',
  });
  formatMod = await vite.ssrLoadModule('/src/format.ts');
  formatLabelsMod = await vite.ssrLoadModule('/src/formatLabels.ts');
  digestMod = await vite.ssrLoadModule('/src/hooks/advisorDigest.ts');
  userPrefsMod = await vite.ssrLoadModule('/src/hooks/useUserPrefs.ts');
  rosterTableMod = await vite.ssrLoadModule('/src/components/RosterTable.tsx');
  hamletInfraMod = await vite.ssrLoadModule('/src/components/HamletInfrastructure.tsx');
  planningTabMod = await vite.ssrLoadModule('/src/components/PlanningTab.tsx');
});

after(async () => {
  if (vite) await vite.close();
});

describe('2.1-3 静态护栏：行数红线与禁用词/旧配色清零', () => {
  it('format.ts <= 120 行，且全 web/src/**/*.{ts,tsx,css} 每文件 <= 400 行', () => {
    const formatLines = fs.readFileSync(path.join(SRC_ROOT, 'format.ts'), 'utf8').split(/\r?\n/).length;
    assert.ok(formatLines <= 120, `format.ts 当前 ${formatLines} 行，超出 120 行红线`);

    const files = walkFiles(SRC_ROOT, ['.ts', '.tsx', '.css']);
    assert.ok(files.length > 20, '应扫描到完整 web/src 源码文件');
    const oversized = [];
    for (const file of files) {
      const count = fs.readFileSync(file, 'utf8').split(/\r?\n/).length;
      if (count > 400) oversized.push(`${path.relative(WEB_ROOT, file)}: ${count}`);
    }
    assert.deepEqual(oversized, [], `以下源码文件超过 400 行红线: ${oversized.join(', ')}`);
  });

  it('全 web/src/ 无 CVaR、无旧版「猪圈」错译、无硬编码 #100f0d 及方向契约元标签', () => {
    const files = walkFiles(SRC_ROOT, ['.ts', '.tsx', '.css']);
    const violations = [];
    for (const file of files) {
      const content = fs.readFileSync(file, 'utf8');
      const rel = path.relative(WEB_ROOT, file);
      if (/cvar/i.test(content)) violations.push(`${rel}: 包含 CVaR`);
      if (content.includes('猪圈')) violations.push(`${rel}: 包含旧错译「猪圈」`);
      if (/#100f0d/i.test(content)) violations.push(`${rel}: 包含旧硬编码暗色 #100f0d`);
      if (/OWN-WORLD|seed:8a57e24ed4b4fb6b/i.test(content)) {
        violations.push(`${rel}: 包含 Direction contract 元标签`);
      }
      if (file.endsWith('.tsx') && /\/\s*100\b/.test(content)) {
        violations.push(`${rel}: 包含 /100 综合分字样`);
      }
    }
    assert.deepEqual(violations, [], `存在禁用词或旧硬编码残留:\n${violations.join('\n')}`);
  });
});

describe('2.1-3 formatLabels 大白话映射与官中对齐', () => {
  it('riskModeLabel 统一输出 保守 / 标准 / 激进', () => {
    assert.equal(formatLabelsMod.riskModeLabel('steady'), '保守');
    assert.equal(formatLabelsMod.riskModeLabel('balanced'), '标准');
    assert.equal(formatLabelsMod.riskModeLabel('bold'), '激进');
    assert.equal(formatMod.riskModeLabel('steady'), '保守');
  });

  it('provisionTierLabel 与 normalizeProvisionTier 统一输出 带足 / 省钱', () => {
    assert.equal(formatLabelsMod.provisionTierLabel('steady'), '带足');
    assert.equal(formatLabelsMod.provisionTierLabel('budget'), '省钱');
    assert.equal(formatLabelsMod.provisionTierLabel('fallback'), '省钱');
    assert.equal(formatLabelsMod.provisionTierLabel(undefined), '带足');
    assert.equal(formatLabelsMod.normalizeProvisionTier('steady'), 'steady');
    assert.equal(formatLabelsMod.normalizeProvisionTier('budget'), 'budget');
    assert.equal(formatLabelsMod.normalizeProvisionTier('fallback'), 'budget');
    assert.equal(formatLabelsMod.normalizeProvisionTier(null), 'steady');
  });

  it('warrens 与 nomad_wagon 默认及官中映射无错译', () => {
    assert.equal(formatLabelsMod.dungeonLabel('warrens'), '兽窟');
    assert.equal(formatLabelsMod.buildingLabel('nomad_wagon'), '游牧民货车');
  });
});

describe('2.1-3 advisorDigest 变更感知校验', () => {
  function makeBasePlanResponse() {
    return {
      schema_version: 2,
      week: 12,
      risk_mode: 'balanced',
      locked_at: '2026-12-09T10:00:00Z',
      last_synced_at: '2026-12-09T10:01:00Z',
      save_fingerprint: 'fp_save_12',
      recalculated: false,
      sync_reason: 'steady',
      active_constraints: null,
      plan_stale_reason: null,
      warnings: [],
      plan: {
        schema_version: 2,
        week: 12,
        plan_id: 'plan_w12_base',
        generated_at: '2026-12-09T10:00:00Z',
        budget_summary: {
          starting_gold: 12000,
          planned_spend: 3200,
          remaining_gold: 8800,
          fiscal_stage: 'balanced',
          breakdown: { skills_gear: 1200, sanitarium_stress: 800, nomad_trinkets: 0, provisions: 1200 },
        },
        checklist: [{ id: 'chk_1', completed: false }],
        quest_recommendations: [],
        hamlet_advice: {},
        warnings: [],
      },
      snapshot: {
        estate_name: '测试庄园',
        game_mode: 'base',
        week: 12,
        in_raid: false,
        total_quests_finished: 11,
        enabled_dlcs: [],
        installed_dlcs: [],
        wallet: { gold: 12000, bust: 10, portrait: 8, deed: 14, crest: 25 },
        dungeon_levels: { crypts: 2, warrens: 1 },
        buildings: [],
        roster: [],
        stage_coach_recruits: [],
        trinket_storage: [],
        nomad_wagon_trinkets: [],
        quests: [],
        town_event: null,
        unknown_fields: [],
      },
      snapshot_summary: {
        estate_name: '测试庄园',
        game_mode: 'base',
        week: 12,
        in_raid: false,
        total_quests_finished: 11,
        wallet: { gold: 12000, bust: 10, portrait: 8, deed: 14, crest: 25 },
        roster_count: 8,
        avg_stress: 18.5,
        unlocked_buildings: ['abbey', 'tavern'],
        checklist_completed: 0,
        checklist_total: 1,
      },
    };
  }

  it('能准确感知 active_constraints 与 plan_stale_reason 变化且同输入稳定', () => {
    const base = makeBasePlanResponse();
    const d0 = digestMod.buildPlanDigest(base);
    assert.equal(d0, digestMod.buildPlanDigest(makeBasePlanResponse()));

    const withConstraints = {
      ...base,
      active_constraints: {
        pin_quest_index: null, pin_heroes: [], ban_heroes: [], keep_heroes: [101],
        torch_strategy: null, gold_reserve_floor: null, pin_actions: [], ban_actions: [],
        hypothetical_exchanges: [], amortization_weeks: null, skip_town_spending: true,
      },
    };
    const dConstraints = digestMod.buildPlanDigest(withConstraints);
    assert.notEqual(dConstraints, d0);

    const withStale = { ...base, plan_stale_reason: '原定首发英雄已进入设施休整，建议手动刷新' };
    const dStale = digestMod.buildPlanDigest(withStale);
    assert.notEqual(dStale, d0);
    assert.notEqual(dStale, dConstraints);
  });
});

describe('2.1-3 useUserPrefs 纯辅助与持久化防非法回退', () => {
  it('readStoredTheme 默认返回 light，仅精确 dark 切暗色，异常与非法值均安全回退', () => {
    assert.equal(userPrefsMod.readStoredTheme(), 'light');

    withMockBrowser({ storage: createMemoryStorage({}) }, () => {
      assert.equal(userPrefsMod.readStoredTheme(), 'light');
    });
    withMockBrowser({ storage: createMemoryStorage({ dd1_advisor_theme: 'dark' }) }, () => {
      assert.equal(userPrefsMod.readStoredTheme(), 'dark');
    });
    withMockBrowser({ storage: createMemoryStorage({ dd1_advisor_theme: 'midnight' }) }, () => {
      assert.equal(userPrefsMod.readStoredTheme(), 'light');
    });
    withMockBrowser({ throwOnGet: true }, () => {
      assert.equal(userPrefsMod.readStoredTheme(), 'light');
    });
  });

  it('applyThemeToDom 同步 documentElement.dataset.theme 与 meta[name="color-scheme"]', () => {
    withMockBrowser({}, ({ docMock, metaAttrs }) => {
      userPrefsMod.applyThemeToDom('dark');
      assert.equal(docMock.documentElement.dataset.theme, 'dark');
      assert.equal(metaAttrs.content, 'dark');
      userPrefsMod.applyThemeToDom('light');
      assert.equal(docMock.documentElement.dataset.theme, 'light');
      assert.equal(metaAttrs.content, 'light');
    });
  });

  it('useUserPrefs 正确读取合法持久化偏好，并对损坏 JSON 与越界枚举安全回退', () => {
    function captureHook(storage) {
      let captured;
      function Probe() {
        captured = userPrefsMod.useUserPrefs();
        return null;
      }
      return withMockBrowser({ storage }, ({ docMock, metaAttrs }) => {
        renderToStaticMarkup(React.createElement(Probe));
        return { captured, docMock, metaAttrs };
      });
    }

    const validStorage = createMemoryStorage({
      dd1_advisor_theme: 'dark',
      dd1_advisor_prefs_v1: JSON.stringify({
        preferredRiskMode: 'bold',
        routeRanks: { 'profile_0::7': 2 },
        provisionTiers: { 'profile_0::7::2': 'budget' },
      }),
    });
    const ok = captureHook(validStorage);
    assert.equal(ok.captured.theme, 'dark');
    assert.equal(ok.captured.preferredRiskMode, 'bold');
    assert.equal(ok.captured.getSelectedRouteRank('profile_0', 7), 2);
    assert.equal(ok.captured.getProvisionTierOverride('profile_0', 7, 2), 'budget');

    // 验证 setTheme 同步写盘与 DOM
    withMockBrowser({ storage: validStorage }, ({ docMock, metaAttrs }) => {
      ok.captured.setTheme('light');
      assert.equal(validStorage.dump().dd1_advisor_theme, 'light');
      assert.equal(docMock.documentElement.dataset.theme, 'light');
      assert.equal(metaAttrs.content, 'light');
    });

    // 损坏 JSON 回退
    const broken = captureHook(createMemoryStorage({ dd1_advisor_prefs_v1: '{invalid-json' }));
    assert.equal(broken.captured.theme, 'light');
    assert.equal(broken.captured.preferredRiskMode, null);
    assert.equal(broken.captured.getSelectedRouteRank('profile_0', 7), null);

    // 非法枚举与越界路线编号回退
    const invalidEnums = captureHook(
      createMemoryStorage({
        dd1_advisor_theme: 'sepia',
        dd1_advisor_prefs_v1: JSON.stringify({
          preferredRiskMode: 'yolo',
          routeRanks: { 'profile_0::7': 99 },
          provisionTiers: { 'profile_0::7::1': 'ultra' },
        }),
      }),
    );
    assert.equal(invalidEnums.captured.theme, 'light');
    assert.equal(invalidEnums.captured.preferredRiskMode, null);
    assert.equal(invalidEnums.captured.getSelectedRouteRank('profile_0', 7), null);
    assert.equal(invalidEnums.captured.getProvisionTierOverride('profile_0', 7, 1), null);
  });
});

describe('2.1-3 次级页签与 What-if 轻触点 SSR 回归（真实 gamedata_calc.json ID）', () => {
  it('RosterTable 渲染「不踢他」古铜锁定态、官中折磨名与统一 1 周解折磨文案', () => {
    const heroClasses = Object.keys(realGamedata.heroes);
    const heroClass = heroClasses.includes('crusader') ? 'crusader' : heroClasses[0];
    const realQuirkId = Object.keys(realGamedata.quirks)[0];
    const realSkillId = Object.keys(realGamedata.heroes[heroClass].combat_skills)[0];

    const html = renderToStaticMarkup(
      React.createElement(rosterTableMod.RosterTable, {
        roster: [
          {
            guid: 101, name: '雷纳德', hero_class: heroClass, class_name_zh: '十字军',
            resolve_level: 2, resolve_xp: 6, xp_to_next: 2, status: 'available',
            building_name: '', hp: 33, max_hp: 33, stress: 112, weapon_rank: 1, armour_rank: 1,
            affliction_type_id: 'abusive', unlocked_combat_skills: [realSkillId],
            selected_combat_skills: [realSkillId], unlocked_camping_skills: [],
            selected_camping_skills: [], trinkets: [],
            quirks: [{ id: realQuirkId, name_zh: '实测怪癖', is_positive: false, is_disease: false, is_locked: false, is_new: false }],
          },
          {
            guid: 102, name: '迪斯马', hero_class: heroClass, class_name_zh: '强盗',
            resolve_level: 1, resolve_xp: 2, xp_to_next: 4, status: 'available',
            building_name: '', hp: 23, max_hp: 23, stress: 12, weapon_rank: 0, armour_rank: 0,
            unlocked_combat_skills: [realSkillId], selected_combat_skills: [realSkillId],
            unlocked_camping_skills: [], selected_camping_skills: [], trinkets: [], quirks: [],
          },
        ],
        management: [
          { guid: 101, name: '雷纳德', action: 'dismiss', reason: '压力偏高建议评估替换', estimated_cost: 0 },
        ],
        heroMeta: {
          '101': {
            stress_tone: 'danger', affliction_name_zh: '暴虐', status_zh: '可出征',
            action_zh: '建议观望/换人', action_tone: 'danger', expected_buildings: [],
          },
        },
        labels: null,
        sortBy: 'default',
        onChangeSortBy: () => {},
        onInspectHero: () => {},
        constraints: {
          pin_quest_index: null, pin_heroes: [], ban_heroes: [], keep_heroes: [101],
          torch_strategy: null, gold_reserve_floor: null, pin_actions: [], ban_actions: [],
          hypothetical_exchanges: [], amortization_weeks: null, skip_town_spending: false,
        },
        onToggleKeepHero: () => {},
      }),
    );

    assert.match(html, /折磨·暴虐/);
    assert.match(html, /休整 1 周即 100% 解除/);
    assert.match(html, /已锁不踢/);
    assert.match(html, /不踢他/);
    assert.match(html, /var\(--brass-fill\)/);
  });

  it('HamletInfrastructure 区分核心 4 区/极暗/DLC，游牧民货车渲染试买/不买轻按钮与折叠原因', () => {
    const trinketIds = Object.keys(realGamedata.trinkets);
    const tidBuy = trinketIds[0];
    const tidFocus = trinketIds[1];
    const tBuy = realGamedata.trinkets[tidBuy];
    const tFocus = realGamedata.trinkets[tidFocus];

    const dungeonsHtml = renderToStaticMarkup(
      React.createElement(hamletInfraMod.DungeonLevelsPanel, {
        dungeonLevels: { crypts: 2, warrens: 1, darkestdungeon: 0, courtyard: 1 },
        totalQuestsFinished: 8,
        labels: null,
      }),
    );
    assert.match(dungeonsHtml, /遗迹/);
    assert.match(dungeonsHtml, /兽窟/);
    assert.match(dungeonsHtml, /核心 4 区/);
    assert.match(dungeonsHtml, /极暗终局/);
    assert.match(dungeonsHtml, /DLC \/ 扩展区/);
    assert.doesNotMatch(dungeonsHtml, /猪圈/);

    const nomadHtml = renderToStaticMarkup(
      React.createElement(hamletInfraMod.TrinketsOverview, {
        storage: [],
        nomad: [
          { id: tidBuy, name_zh: '实测饰品甲', rarity: tBuy.rarity || 'rare', price: 7500 },
          { id: tidFocus, name_zh: '实测饰品乙', rarity: tFocus.rarity || 'uncommon', price: 4500 },
        ],
        nomadAdvice: [
          { trinket_id: tidBuy, action_id: `nomad_trinket:${tidBuy}`, decision: 'buy', plain_reason_zh: '本周值得直接入手' },
          { trinket_id: tidFocus, action_id: `nomad_trinket:${tidFocus}`, decision: 'skip_budget_focus', plain_reason_zh: '现金先保核心整备' },
        ],
        labels: null,
        constraints: {
          pin_quest_index: null, pin_heroes: [], ban_heroes: [], keep_heroes: [],
          torch_strategy: null, gold_reserve_floor: null,
          pin_actions: [`nomad_trinket:${tidFocus}`], ban_actions: [],
          hypothetical_exchanges: [], amortization_weeks: null, skip_town_spending: false,
        },
        onTogglePinAction: () => {},
        onToggleBanAction: () => {},
      }),
    );
    assert.match(nomadHtml, /游牧民货车在售饰品/);
    assert.match(nomadHtml, /已试买/);
    assert.match(nomadHtml, /不买/);
    assert.match(nomadHtml, /<details class="fold-details">/);
    assert.match(nomadHtml, /本周值得直接入手/);
  });

  it('PlanningTab 对齐 never_again_enforced / recommended_core_count 并以大白话展示风险风格', () => {
    const html = renderToStaticMarkup(
      React.createElement(planningTabMod.PlanningTab, {
        data: {
          schema_version: 2, week: 18, risk_mode: 'steady', locked_at: '', last_synced_at: '',
          save_fingerprint: 'fp18', recalculated: false, sync_reason: '', warnings: [],
          snapshot: {
            estate_name: '光照测试', game_mode: 'radiant', week: 18, in_raid: false,
            total_quests_finished: 17, enabled_dlcs: [], installed_dlcs: [],
            wallet: { gold: 15000, bust: 5, portrait: 5, deed: 5, crest: 20 },
            dungeon_levels: {}, buildings: [], roster: [], stage_coach_recruits: [],
            trinket_storage: [], nomad_wagon_trinkets: [], quests: [], town_event: null, unknown_fields: [],
          },
          snapshot_summary: {
            estate_name: '光照测试', game_mode: 'radiant', week: 18, in_raid: false,
            total_quests_finished: 17, wallet: { gold: 15000, bust: 5, portrait: 5, deed: 5, crest: 20 },
            roster_count: 10, avg_stress: 14, unlocked_buildings: [], checklist_completed: 0, checklist_total: 0,
          },
          plan: {
            schema_version: 2, week: 18, plan_id: 'p18', generated_at: '',
            budget_summary: { starting_gold: 15000, planned_spend: 0, remaining_gold: 15000, breakdown: { skills_gear: 0, sanitarium_stress: 0, nomad_trinkets: 0, provisions: 0 } },
            checklist: [], quest_recommendations: [], warnings: [],
            hamlet_advice: {
              recruits: [], hero_management: [], building_priorities: [], horizon_warnings: [],
              past_trend_summary: '第 18 周资金稳步上行。',
              endgame_roster_tracker: {
                target_lv6_count: 16, current_lv5_plus: 6, never_again_enforced: false,
                recommended_core_count: 12,
                role_gaps: [{ role: '主奶位', current: 2, target: 4, note: '补足主力奶妈' }],
              },
            },
          },
        },
        history: [{ week: 18, gold: 15000, heirlooms: { bust: 5, portrait: 5, deed: 5, crest: 20 }, roster_count: 10, avg_stress: 14, deaths: 0 }],
        brief: { schema_version: 2, week: 18, plan_id: 'p18', char_count: 42, markdown: '# 第 18 周简报' },
        isCopyingBrief: false,
        onRefreshBrief: () => {},
        onCopyBrief: () => {},
      }),
    );

    assert.match(html, /终局核心梯队进度（可复用）/);
    assert.match(html, /推荐核心 12 人/);
    assert.match(html, /风险风格：保守/);
    assert.match(html, /光照模式/);
    assert.match(html, /# 第 18 周简报/);
  });
});
