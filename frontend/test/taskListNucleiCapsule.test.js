import assert from 'node:assert/strict';
import fs from 'node:fs';
import test, { afterEach } from 'node:test';
import * as Vue from 'vue';
import { createSSRApp, h } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { parse, compileTemplate, compileStyle } from 'vue/compiler-sfc';
import { i18n } from '../src/i18n/index.js';

const taskListSource = fs.readFileSync(new URL('../src/views/TaskList.vue', import.meta.url), 'utf8');
const { descriptor } = parse(taskListSource);

afterEach(() => {
  i18n.global.locale.value = 'zh-CN';
});

function extractTaskStatisticBlock() {
  const templateContent = descriptor.template.content;
  const taskTabStart = templateContent.indexOf(':dataSource="taskList"');
  assert.notEqual(taskTabStart, -1, '未找到 taskList 表格区块');

  const statMarker = '<template v-else-if="column.key === \'statistic\'">';
  const statStart = templateContent.indexOf(statMarker, taskTabStart);
  assert.notEqual(statStart, -1, '未找到 task 页签的 statistic 列模板');

  const innerStart = statStart + statMarker.length;
  const optionsMarker = '<template v-else-if="column.key === \'options\'">';
  const optionsStart = templateContent.indexOf(optionsMarker, innerStart);
  assert.notEqual(optionsStart, -1, '未找到紧随 statistic 列后的 options 模板');

  const innerEnd = templateContent.lastIndexOf('</template>', optionsStart);
  assert.ok(innerEnd > innerStart, 'statistic 列结束标签位置异常');
  return templateContent.slice(innerStart, innerEnd).trim();
}

function extractEnterpriseStatisticBlock() {
  const templateContent = descriptor.template.content;
  const entTabStart = templateContent.indexOf(':dataSource="enterpriseTaskList"');
  assert.notEqual(entTabStart, -1, '未找到 enterpriseTaskList 表格区块');

  const statMarker = '<template v-else-if="column.key === \'statistic\'">';
  const statStart = templateContent.indexOf(statMarker, entTabStart);
  assert.notEqual(statStart, -1, '未找到 enterprise 页签的 statistic 列模板');

  const innerStart = statStart + statMarker.length;
  const syncMarker = '<template v-else-if="column.key === \'sync_status\'">';
  const syncStart = templateContent.indexOf(syncMarker, innerStart);
  assert.notEqual(syncStart, -1, '未找到紧随 enterprise statistic 列后的 sync_status 模板');

  const innerEnd = templateContent.lastIndexOf('</template>', syncStart);
  assert.ok(innerEnd > innerStart, 'enterprise statistic 列结束标签位置异常');
  return templateContent.slice(innerStart, innerEnd).trim();
}

function compileBlockRenderer(block, id) {
  const compiled = compileTemplate({
    source: `<div>${block}</div>`,
    filename: 'TaskList.vue',
    id,
    compilerOptions: {
      mode: 'function',
    },
  });
  assert.deepEqual(compiled.errors, [], `模板编译失败: ${compiled.errors.join('; ')}`);
  const factory = new Function('Vue', `${compiled.code}\nreturn render;`);
  return factory(Vue);
}

const renderStatistic = compileBlockRenderer(extractTaskStatisticBlock(), 'task-list-statistic-test');
const renderEnterpriseStatistic = compileBlockRenderer(
  extractEnterpriseStatisticBlock(),
  'task-list-enterprise-statistic-test',
);

async function renderWithRenderer(renderer, record) {
  const app = createSSRApp({
    render() {
      return renderer({
        record,
        taskText: (...args) => i18n.global.t(...args),
      }, {});
    },
  });
  app.component('ATooltip', {
    props: { title: String },
    render() {
      return h('span', { class: 'tooltip-stub', 'data-title': this.title }, this.$slots.default?.());
    },
  });
  return renderToString(app);
}

async function renderCell(record) {
  return renderWithRenderer(renderStatistic, record);
}

async function renderEnterpriseCell(record) {
  return renderWithRenderer(renderEnterpriseStatistic, record);
}

test('TaskList 资产统计列：仅命中 Nuclei 时展示火山橙 Nuclei 胶囊与多语言 Tooltip', async () => {
  const record = {
    statistic: {
      site_cnt: 3,
      domain_cnt: 2,
      ip_cnt: 1,
      wih_cnt: 0,
      vuln_cnt: 0,
      nuclei_result_cnt: 4,
    },
  };

  for (const [locale, expectedTooltip] of [
    ['zh-CN', 'Nuclei 漏洞: 4'],
    ['en-US', 'Nuclei vulnerabilities: 4'],
    ['ru-RU', 'Уязвимостей Nuclei: 4'],
  ]) {
    i18n.global.locale.value = locale;
    const html = await renderCell(record);
    assert.match(html, /class="stat-capsule nuclei"/);
    assert.match(html, /<span class="stat-lbl">Nuclei<\/span><span class="stat-num">4<\/span>/);
    assert.ok(html.includes(`data-title="${expectedTooltip}"`), `${locale}: missing tooltip ${expectedTooltip}`);
    assert.doesNotMatch(html, /class="stat-capsule vuln"/);
    assert.doesNotMatch(html, /class="stat-capsule wih"/);
  }
});

test('TaskList 资产统计列：同时存在内置风险与 Nuclei 检出时独立并列展示', async () => {
  const html = await renderCell({
    statistic: {
      site_cnt: 10,
      domain_cnt: 5,
      ip_cnt: 4,
      wih_cnt: 2,
      vuln_cnt: 3,
      nuclei_result_cnt: 7,
    },
  });

  assert.match(html, /class="stat-capsule vuln"><span class="stat-lbl">风险<\/span><span class="stat-num">3<\/span>/);
  assert.match(html, /class="stat-capsule nuclei"><span class="stat-lbl">Nuclei<\/span><span class="stat-num">7<\/span>/);
  assert.ok(html.indexOf('class="stat-capsule vuln"') < html.indexOf('class="stat-capsule nuclei"'));
});

test('TaskList 资产统计列：nuclei_result_cnt 为 0 或缺失时隐藏 Nuclei 胶囊，无 statistic 时回退占位符', async () => {
  for (const statistic of [
    { site_cnt: 1, domain_cnt: 1, ip_cnt: 1, nuclei_result_cnt: 0 },
    { site_cnt: 1, domain_cnt: 1, ip_cnt: 1 },
  ]) {
    const html = await renderCell({ statistic });
    assert.doesNotMatch(html, /class="stat-capsule nuclei"/);
  }

  const emptyHtml = await renderCell({});
  assert.doesNotMatch(emptyHtml, /task-stats-capsules/);
  assert.match(emptyHtml, />-<\/span>/);
});

test('TaskList 企业测绘「核心/投资」列：独立语义类名并在 0 值时附加 is-zero 降噪', async () => {
  const activeHtml = await renderEnterpriseCell({
    statistic: { asset_cnt: 18, invest_cnt: 5 },
  });
  assert.match(activeHtml, /class="stat-capsule core"><span class="stat-lbl">核心<\/span><span class="stat-num">13<\/span>/);
  assert.match(activeHtml, /class="stat-capsule invest"><span class="stat-lbl">对外投资<\/span><span class="stat-num">5<\/span>/);

  const zeroInvestHtml = await renderEnterpriseCell({
    statistic: { asset_cnt: 6, invest_cnt: 0 },
  });
  assert.match(zeroInvestHtml, /class="stat-capsule core"><span class="stat-lbl">核心<\/span><span class="stat-num">6<\/span>/);
  assert.match(zeroInvestHtml, /class="stat-capsule invest is-zero"><span class="stat-lbl">对外投资<\/span><span class="stat-num">0<\/span>/);

  const allZeroHtml = await renderEnterpriseCell({
    statistic: { asset_cnt: 0, invest_cnt: 0 },
  });
  assert.match(allZeroHtml, /class="stat-capsule core is-zero">/);
  assert.match(allZeroHtml, /class="stat-capsule invest is-zero">/);
});

test('TaskList 资产侦查「资产统计」列：站点/域名/IP 在 0 值时降级为 is-zero，非零时激活语义类名', async () => {
  const mixedHtml = await renderCell({
    statistic: { site_cnt: 0, domain_cnt: 4, ip_cnt: 0, wih_cnt: 2 },
  });
  assert.match(mixedHtml, /class="stat-capsule site is-zero"><span class="stat-lbl">站点<\/span><span class="stat-num">0<\/span>/);
  assert.match(mixedHtml, /class="stat-capsule domain"><span class="stat-lbl">域名<\/span><span class="stat-num">4<\/span>/);
  assert.match(mixedHtml, /class="stat-capsule ip is-zero"><span class="stat-lbl">IP<\/span><span class="stat-num">0<\/span>/);
  assert.match(mixedHtml, /class="stat-capsule wih"><span class="stat-lbl">WIH<\/span><span class="stat-num">2<\/span>/);
});

test('TaskList 编译后样式表包含 6 维 Fluent 2 明/暗/壁纸配色且无 scoped :global 截断泄漏', () => {
  const compiledCss = descriptor.styles.map((s) => {
    const res = compileStyle({
      source: s.content,
      filename: 'TaskList.vue',
      id: 'data-v-tasklist',
      scoped: Boolean(s.scoped),
    });
    assert.deepEqual(res.errors, [], `样式编译失败: ${res.errors.join('; ')}`);
    return res.code;
  }).join('\n');

  // 严禁出现被 scoped 截断为裸 body.dark-mode / body.has-bg-image 的全局泄漏选择器
  assert.doesNotMatch(compiledCss, /^body\.(dark-mode|has-bg-image)(:not\(\.dark-mode\)|\.dark-mode)?\s*\{/m);

  // 浅色 6 维 Fluent 2 语义色
  assert.match(compiledCss, /\.stat-capsule\.core\[data-v-tasklist\]:not\(\.is-zero\)[\s\S]*?color:\s*#0F6CBD;/);
  assert.match(compiledCss, /\.stat-capsule\.invest\[data-v-tasklist\]:not\(\.is-zero\)[\s\S]*?color:\s*#5B5FC7;/);
  assert.match(compiledCss, /\.stat-capsule\.site\[data-v-tasklist\]:not\(\.is-zero\)\s*\{[^}]*color:\s*#026E72;/);
  assert.match(compiledCss, /\.stat-capsule\.ip\[data-v-tasklist\]:not\(\.is-zero\)\s*\{[^}]*color:\s*#107C10;/);
  assert.match(compiledCss, /\.stat-capsule\.vuln\[data-v-tasklist\]\s*\{[^}]*color:\s*#C50F1F;/);
  assert.match(compiledCss, /\.stat-capsule\.nuclei\[data-v-tasklist\]\s*\{[^}]*background:\s*rgba\(216,\s*144,\s*0,\s*0\.10\);[^}]*color:\s*#8A5300;/);

  // 0 值中性降噪规则
  assert.match(compiledCss, /\.stat-capsule\.is-zero\[data-v-tasklist\]\s*\{[^}]*color:\s*var\(--arl-text-muted\);/);

  // 暗黑模式提亮语义色
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.core:not\(\.is-zero\)[\s\S]*?color:\s*#62ABF5;/);
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.invest:not\(\.is-zero\)[\s\S]*?color:\s*#9DA0F8;/);
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.site:not\(\.is-zero\)\s*\{[^}]*color:\s*#4FD1D5;/);
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.ip:not\(\.is-zero\)\s*\{[^}]*color:\s*#5EC05E;/);
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.vuln\s*\{[^}]*color:\s*#F1707B;/);
  assert.match(compiledCss, /body\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule\.nuclei\s*\{[^}]*color:\s*#F2C94C;/);

  // 自定义壁纸模式（浅色壁纸 + 暗黑壁纸）对比度加固
  assert.match(compiledCss, /body\.has-bg-image:not\(\.dark-mode\)\s+\.task-stats-capsules\s+\.stat-capsule:not\(\.is-zero\)\s*\{[^}]*color-mix\(/);
  assert.match(compiledCss, /body\.has-bg-image\.dark-mode\s+\.task-stats-capsules\s+\.stat-capsule:not\(\.is-zero\)\s*\{[^}]*color-mix\(/);
});
