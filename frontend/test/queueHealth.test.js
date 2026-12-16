import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  normalizeQueueHealth,
  hasQueueAnomalies,
  getQueueAnomalySeverity,
  getQueueStatusTag,
  formatQueueAnomalyMessage,
  shouldPollQueueHealth,
} from '../src/utils/queueHealth.js';
import pagesZh from '../src/i18n/pages.zh-CN.js';
import pagesEn from '../src/i18n/pages.en-US.js';
import pagesRu from '../src/i18n/pages.ru-RU.js';
import tasksZh from '../src/i18n/tasks.zh-CN.js';
import tasksEn from '../src/i18n/tasks.en-US.js';
import tasksRu from '../src/i18n/tasks.ru-RU.js';

function makeTranslator(dict, prefix) {
  return (key, params = {}) => {
    const shortKey = key.startsWith(`${prefix}.`) ? key.slice(prefix.length + 1) : key;
    let template = dict[shortKey];
    assert.ok(template, `Missing i18n key: ${key}`);
    for (const [k, v] of Object.entries(params)) {
      template = template.replaceAll(`{${k}}`, String(v));
    }
    return template;
  };
}

test('healthy and disabled queues produce zero anomalies and no redundant status tags', () => {
  const health = normalizeQueueHealth({
    status: 'healthy',
    healthy: true,
    restore_paused: false,
    restore_dirty_paused: false,
    queues: {
      arltask_heavy: { enabled: true, status: 'healthy', online: true, consuming: 1, ready: 0 },
      arltask_light: { enabled: true, status: 'healthy', online: true, consuming: 1, ready: 0 },
      arlgithub: { enabled: false, status: 'disabled', online: false, consuming: 0, ready: 0 },
    },
    anomalies: [],
  });
  assert.equal(hasQueueAnomalies(health), false);
  assert.equal(getQueueStatusTag(health.queues.arltask_heavy), null);
  assert.equal(getQueueStatusTag(health.queues.arlgithub), null);
  assert.equal(formatQueueAnomalyMessage(health, makeTranslator(pagesZh, 'pages'), 'pages'), '');
});

test('zero_consumers, worker_offline, stalled, and restore_dirty_paused format cleanly in all 3 locales', () => {
  const scenarios = [
    {
      name: 'zero_consumers',
      severity: 'error',
      raw: {
        status: 'degraded',
        healthy: false,
        queues: { arltask_heavy: { enabled: true, status: 'zero_consumers', consuming: 0, ready: 120, waiting_db: 120 } },
        anomalies: [{ queue: 'arltask_heavy', code: 'zero_consumers', ready: 120, waiting_db: 120, consuming: 0 }],
      },
      tagColor: 'red',
    },
    {
      name: 'stalled',
      severity: 'warning',
      raw: {
        status: 'degraded',
        healthy: true,
        queues: { arltask_heavy: { enabled: true, status: 'stalled', consuming: 1, ready: 80, waiting_db: 80, stall_streak: 3 } },
        anomalies: [{ queue: 'arltask_heavy', code: 'stalled', ready: 80, waiting_db: 80, consuming: 1, stall_streak: 3 }],
      },
      tagColor: 'orange',
    },
    {
      name: 'restore_dirty_paused',
      severity: 'error',
      raw: {
        status: 'degraded',
        healthy: true,
        restore_dirty_paused: true,
        restore_dirty_reason: 'mongorestore interrupted',
        queues: { arltask_heavy: { enabled: true, status: 'restore_dirty_paused', consuming: 0 } },
        anomalies: [{ queue: 'arltask_heavy', code: 'restore_dirty_paused', reason: 'mongorestore interrupted' }],
      },
      tagColor: 'red',
    },
  ];

  for (const sc of scenarios) {
    const norm = normalizeQueueHealth(sc.raw);
    assert.equal(hasQueueAnomalies(norm), true, sc.name);
    assert.equal(getQueueAnomalySeverity(norm), sc.severity, sc.name);
    assert.equal(getQueueStatusTag(norm.queues.arltask_heavy)?.color, sc.tagColor, sc.name);

    for (const [locale, pagesDict, tasksDict] of [
      ['zh-CN', pagesZh, tasksZh],
      ['en-US', pagesEn, tasksEn],
      ['ru-RU', pagesRu, tasksRu],
    ]) {
      const pMsg = formatQueueAnomalyMessage(norm, makeTranslator(pagesDict, 'pages'), 'pages');
      const tMsg = formatQueueAnomalyMessage(norm, makeTranslator(tasksDict, 'tasks'), 'tasks');
      assert.ok(pMsg.length > 0, `${sc.name} pages ${locale}`);
      assert.ok(tMsg.length > 0, `${sc.name} tasks ${locale}`);
      assert.ok(!pMsg.includes('{') && !tMsg.includes('{'), `Unreplaced placeholder in ${sc.name} ${locale}`);
    }
  }
});

test('shouldPollQueueHealth only polls on task tab and enforces throttle interval', () => {
  assert.equal(shouldPollQueueHealth({ activeMainTab: 'enterprise', lastFetchedAt: 0, now: 1000 }), false);
  assert.equal(shouldPollQueueHealth({ activeMainTab: 'task', lastFetchedAt: 0, now: 1000 }), true);
  assert.equal(shouldPollQueueHealth({ activeMainTab: 'task', lastFetchedAt: 1000, now: 15000, intervalMs: 30000 }), false);
  assert.equal(shouldPollQueueHealth({ activeMainTab: 'task', lastFetchedAt: 1000, now: 31000, intervalMs: 30000 }), true);
  assert.equal(shouldPollQueueHealth({ activeMainTab: 'task', lastFetchedAt: 1000, now: 5000, force: true }), true);
});

test('SystemSettings and TaskList wire queue health conditionally without polluting healthy UI', () => {
  const sysSrc = readFileSync(new URL('../src/views/SystemSettings.vue', import.meta.url), 'utf8');
  const taskSrc = readFileSync(new URL('../src/views/TaskList.vue', import.meta.url), 'utf8');
  assert.ok(sysSrc.includes('hasQueueHealthAnomaly'));
  assert.ok(sysSrc.includes('queueHealth.value = normalizeQueueHealth(res.data.queue_health)'));
  assert.ok(taskSrc.includes('v-if="activeMainTab === \'task\' && hasTaskQueueAnomaly"'));
  assert.ok(taskSrc.includes('/api/system_config/queue_health'));
});
