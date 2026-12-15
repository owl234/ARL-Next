import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import { computed, ref } from 'vue';
import { parse, compileScript } from 'vue/compiler-sfc';
import { i18n } from '../src/i18n/index.js';
import {
  CURRENT_THEME_PALETTE_VERSION,
  DARK_ACCENT_COLOR_MAP,
  DEFAULT_ENTERPRISE_THEME_COLOR,
  ENTERPRISE_THEME_PRESETS,
  LEGACY_THEME_COLOR_MAP,
  THEME_PALETTE_VERSION_KEY,
  resolveDarkAccentColor,
  resolveDarkAccentHoverColor,
  resolveInitialThemeColor,
} from '../src/utils/theme.js';

const pageText = (...args) => i18n.global.t(...args);

function createMemoryStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => { store.set(key, String(value)); },
    removeItem: (key) => { store.delete(key); },
    dump: () => Object.fromEntries(store.entries()),
  };
}

function readDashboardBindings() {
  const source = fs.readFileSync(new URL('../src/views/Dashboard.vue', import.meta.url), 'utf8');
  const { descriptor } = parse(source);
  const { scriptSetupAst } = compileScript(descriptor, { id: 'Dashboard.vue' });
  const bindings = {};
  for (const node of scriptSetupAst) {
    if (node.type !== 'VariableDeclaration') continue;
    for (const item of node.declarations) {
      if (item.id.type === 'Identifier' && item.init) {
        bindings[item.id.name] = descriptor.scriptSetup.content.slice(item.init.start, item.init.end);
      }
    }
  }
  return { source, descriptor, bindings };
}

test('resolveInitialThemeColor 默认落入 Fluent 微软蓝 #0F6CBD，并对 v1/v2 旧预设执行一次性平滑迁移', () => {
  // 1. 全新浏览器：默认落入微软蓝 #0F6CBD 并写入 v3 标记
  const fresh = createMemoryStorage();
  assert.equal(resolveInitialThemeColor(fresh), DEFAULT_ENTERPRISE_THEME_COLOR);
  assert.equal(fresh.getItem('themeColor'), '#0F6CBD');
  assert.equal(fresh.getItem(THEME_PALETTE_VERSION_KEY), CURRENT_THEME_PALETTE_VERSION);

  // 2. 存量 v1（多巴胺）与 v2（深暗）旧预设平滑映射至 Fluent 2 明朗企业色
  for (const [legacy, expected] of Object.entries(LEGACY_THEME_COLOR_MAP)) {
    const store = createMemoryStorage({ themeColor: legacy, [THEME_PALETTE_VERSION_KEY]: '2' });
    assert.equal(resolveInitialThemeColor(store), expected);
    assert.equal(store.getItem('themeColor'), expected);
    assert.equal(store.getItem(THEME_PALETTE_VERSION_KEY), CURRENT_THEME_PALETTE_VERSION);
  }

  // 3. 自定义壁纸提取的 rgb(...) 颜色保持不动，仅写入 v3 标记
  const wallpaperStore = createMemoryStorage({ themeColor: 'rgb(42, 86, 128)' });
  assert.equal(resolveInitialThemeColor(wallpaperStore), 'rgb(42, 86, 128)');
  assert.equal(wallpaperStore.getItem('themeColor'), 'rgb(42, 86, 128)');
  assert.equal(wallpaperStore.getItem(THEME_PALETTE_VERSION_KEY), CURRENT_THEME_PALETTE_VERSION);

  // 4. 已迁移 v3 后不再覆写用户后续选择
  const migratedStore = createMemoryStorage({
    themeColor: '#fa541c',
    [THEME_PALETTE_VERSION_KEY]: CURRENT_THEME_PALETTE_VERSION,
  });
  assert.equal(resolveInitialThemeColor(migratedStore), '#fa541c');

  // 5. 存储异常时安全回落默认微软蓝
  const brokenStorage = {
    getItem() { throw new Error('storage blocked'); },
  };
  assert.equal(resolveInitialThemeColor(brokenStorage), DEFAULT_ENTERPRISE_THEME_COLOR);
});

test('Layout.vue 已切换为 Fluent 2 浅色侧栏与 5 组明朗企业预设，清除多巴胺色值', () => {
  const layoutSource = fs.readFileSync(new URL('../src/views/Layout.vue', import.meta.url), 'utf8');
  assert.equal(ENTERPRISE_THEME_PRESETS.length, 5);
  for (const preset of ENTERPRISE_THEME_PRESETS) {
    assert.ok(layoutSource.includes(`key="${preset.key}"`), `missing preset ${preset.key}`);
  }
  assert.match(layoutSource, /#F3F2F1/);
  assert.match(layoutSource, /:theme="\(isDarkMode \|\| hasBgImage\) \? 'dark' : 'light'"/);
  assert.doesNotMatch(layoutSource, /#eb2f96|#fa541c|#87d068|layout\.pink/);
});

test('Dashboard.vue 符合 Microsoft Defender EASM 极简结构并修复 stop/error 状态分支', () => {
  const { source, descriptor } = readDashboardBindings();
  const template = descriptor.template.content;

  // 去多巴胺与去灰框套框断言
  assert.doesNotMatch(source, /card-ambient-glow/);
  assert.doesNotMatch(source, /vuln-pill\.(critical|high|medium|low|arl)/);
  assert.doesNotMatch(source, /#fa541c|#eb2f96|#722ed1|#a855f7|#9333ea/i);

  // Defender EASM Command Bar + 堆叠条 + 无框极简列表
  assert.match(template, /class="meta-command-bar"/);
  assert.match(template, /class="vuln-stack-bar"/);
  assert.match(template, /class="log-list-row"/);
  assert.match(template, /class="task-list-row"/);
  assert.doesNotMatch(template, /todayNewWebsitesCount/);

  // 修复 stop / error 状态图标与样式分支
  assert.match(template, /PauseCircleOutlined v-else-if="task\.status === 'stop'"/);
  assert.match(template, /CloseCircleOutlined v-else-if="task\.status === 'error'"/);
  assert.match(source, /\.task-status-pill\.stop\s*\{/);
});

test('Dashboard.vue 趋势图与漏洞环形图采用 Fluent 2 双模式明朗色板且自动防撞色', () => {
  const { bindings } = readDashboardBindings();
  const trendOptions = [];
  const vulnOptions = [];

  const runCharts = ({ isDark, themeColor }) => {
    const context = vm.createContext({
      pageText,
      ref,
      computed,
      chartRef: ref({}),
      vulnChartRef: ref({}),
      myChart: { setOption: (opt) => trendOptions.push(opt) },
      myVulnChart: { setOption: (opt) => vulnOptions.push(opt), off() {}, on() {} },
      lastTrendData: { days: ['12-14', '12-15'], assets: [10, 12], vulns: [2, 3], leaks: [1, 0], cves: [4, 2] },
      stats: ref({ vuln: { nuclei_critical: 1, nuclei_high: 2, nuclei_medium: 3, nuclei_low: 4, arl_total: 5 } }),
      isDarkMode: ref(isDark),
      trendFilter: ref('all'),
      vulnEngineMode: ref('all'),
      router: { push() {} },
      document: { documentElement: {} },
      getComputedStyle: () => ({ getPropertyValue: () => themeColor }),
      echarts: { graphic: { LinearGradient: class { constructor(...args) { this.args = args; } } } },
    });
    vm.runInContext(`globalThis.colorToRgba = (${bindings.colorToRgba})`, context);
    vm.runInContext(`globalThis.renderTrendChart = (${bindings.renderTrendChart})`, context);
    vm.runInContext(`globalThis.renderVulnChart = (${bindings.renderVulnChart})`, context);
    context.renderTrendChart();
    context.renderVulnChart();
  };

  // 浅色默认微软蓝
  runCharts({ isDark: false, themeColor: '#0F6CBD' });
  const lightTrend = trendOptions.at(-1);
  for (const s of lightTrend.series) {
    assert.equal(s.lineStyle?.shadowBlur, undefined, 'trend series should not use neon shadowBlur');
  }
  const lightVulnColors = [...vulnOptions.at(-1).series[0].data.map((d) => d.itemStyle.color)];
  assert.deepEqual(lightVulnColors, ['#C50F1F', '#DA3B01', '#D89000', '#0078D4', '#038387']);

  // Fluent 2 Dark 明朗高可读色阶
  runCharts({ isDark: true, themeColor: '#0F6CBD' });
  const darkVulnColors = [...vulnOptions.at(-1).series[0].data.map((d) => d.itemStyle.color)];
  assert.deepEqual(darkVulnColors, ['#F1707B', '#F08A5D', '#F2C94C', '#479EF5', '#4FD1D5']);

  // 琥珀橙主题 (#CA5010) 下代码泄露线自动规避撞色
  runCharts({ isDark: false, themeColor: '#CA5010' });
  const amberTrend = trendOptions.at(-1);
  assert.notEqual(
    amberTrend.series[0].itemStyle.color.toLowerCase(),
    amberTrend.series[2].itemStyle.color.toLowerCase(),
  );

  // 海青主题 (#038387) 下 CVE 情报线自动规避撞色
  runCharts({ isDark: false, themeColor: '#038387' });
  const tealTrend = trendOptions.at(-1);
  assert.notEqual(
    tealTrend.series[0].itemStyle.color.toLowerCase(),
    tealTrend.series[3].itemStyle.color.toLowerCase(),
  );
});

test('全站 UI Review Wave 1-3 回归保护：深色变量作用域、对比度提亮、图标导入、表格溢出与重复保存栏', () => {
  // 1. 深色主题前景色提亮（保证 #292929 炭灰底高可读性）
  for (const [lightHex, expectedDark] of Object.entries(DARK_ACCENT_COLOR_MAP)) {
    assert.equal(resolveDarkAccentColor(lightHex), expectedDark);
  }
  assert.equal(resolveDarkAccentHoverColor('#0F6CBD'), '#62ABF5');
  assert.match(resolveDarkAccentColor('#112233'), /^#[0-9a-f]{6}$/);
  assert.match(resolveDarkAccentColor('rgb(20, 60, 120)'), /^rgb\(\d+, \d+, \d+\)$/);

  // 2. Dashboard.vue 深色 token 绑定在同级 .is-dark-mode（规避 scoped :global 遮蔽），且日志映射收敛内部函数名与 CVE 胶囊
  const { source, descriptor, bindings } = readDashboardBindings();
  assert.match(descriptor.template.content, /'is-dark-mode':\s*isDarkMode/);
  assert.match(source, /\.dashboard-container\.is-dark-mode\s*\{/);
  assert.doesNotMatch(source, /:global\(body\.dark-mode\)\s+\.dashboard-container/);

  const logCtx = vm.createContext({ pageText });
  vm.runInContext(`globalThis.resolveLogSourceTag = (${bindings.resolveLogSourceTag})`, logCtx);
  vm.runInContext(`globalThis.getLogMeta = (${bindings.getLogMeta})`, logCtx);
  assert.equal(logCtx.resolveLogSourceTag('run_forever'), pageText('pages.logTagSchedulerHeartbeat'));
  assert.equal(logCtx.resolveLogSourceTag('_run_task_with_managed_signal'), pageText('pages.logTagTaskExecution'));
  assert.equal(logCtx.resolveLogSourceTag('run_threat_task_worker'), pageText('pages.logTagThreatMonitor'));
  const cveMeta = logCtx.getLogMeta({ message: 'New CVE found: CVE-2026-149771 (severity=critical, pocs=1)', level: 'info' });
  assert.equal(cveMeta.mainText, 'CVE-2026-149771');
  assert.match(cveMeta.desc, /severity=critical, pocs=1/);

  // 3. TaskList.vue 补全 AppstoreOutlined 导入，PlanningTasks.vue 表格开启横向滚动保护，PolicyDetail.vue 移除底部重复保存栏
  const taskListSource = fs.readFileSync(new URL('../src/views/TaskList.vue', import.meta.url), 'utf8');
  assert.match(taskListSource, /\bAppstoreOutlined\b/);

  const planningSource = fs.readFileSync(new URL('../src/views/PlanningTasks.vue', import.meta.url), 'utf8');
  assert.match(planningSource, /:scroll="\{\s*x:\s*'max-content'\s*\}"/);

  const policyDetailSource = fs.readFileSync(new URL('../src/views/PolicyDetail.vue', import.meta.url), 'utf8');
  assert.doesNotMatch(policyDetailSource, /policy-footer-actions/);

  // 4. .arl-table-card 严禁设置 overflow: hidden，避免破坏 AntD sticky 表头吸顶参照系
  const styleSource = fs.readFileSync(new URL('../src/style.css', import.meta.url), 'utf8');
  const cardMatch = styleSource.match(/\.arl-table-card\s*\{[^}]*\}/);
  assert.ok(cardMatch, 'missing .arl-table-card rule');
  assert.doesNotMatch(cardMatch[0], /overflow\s*:\s*hidden/);
});
