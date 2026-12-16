/**
 * 队列健康状态归一化与异常文案构造（纯函数，与视图解耦）。
 */

export const MANAGED_QUEUE_KEYS = ['arltask_heavy', 'arltask_light', 'arlgithub'];

const QUEUE_LABEL_I18N_KEY = {
  arltask_heavy: 'queueLabelHeavy',
  arltask_light: 'queueLabelLight',
  arlgithub: 'queueLabelGithub',
  all: 'queueLabelAll',
};

const CRITICAL_ANOMALY_CODES = new Set([
  'worker_offline',
  'zero_consumers',
  'broker_error',
  'restore_dirty_paused',
]);

export function normalizeQueueHealth(raw) {
  const src = raw && typeof raw === 'object' ? raw : {};
  const queuesRaw = src.queues && typeof src.queues === 'object' ? src.queues : {};
  const queues = {};
  for (const key of MANAGED_QUEUE_KEYS) {
    const q = queuesRaw[key] && typeof queuesRaw[key] === 'object' ? queuesRaw[key] : null;
    if (q) {
      queues[key] = {
        enabled: Boolean(q.enabled),
        target_concurrency: Number(q.target_concurrency ?? 0),
        runtime_concurrency: q.runtime_concurrency ?? null,
        online: Boolean(q.online),
        consuming: Number(q.consuming ?? 0),
        ready: Number(q.ready ?? 0),
        active: Number(q.active ?? 0),
        reserved: Number(q.reserved ?? 0),
        waiting_db: Number(q.waiting_db ?? 0),
        stall_streak: Number(q.stall_streak ?? 0),
        status: String(q.status || 'healthy'),
      };
    }
  }
  const anomalies = Array.isArray(src.anomalies)
    ? src.anomalies.filter((item) => item && typeof item === 'object' && item.code)
    : [];

  return {
    updated_at: Number(src.updated_at || 0),
    status: String(src.status || 'healthy'),
    healthy: src.healthy !== false,
    restore_paused: Boolean(src.restore_paused),
    restore_dirty_paused: Boolean(src.restore_dirty_paused),
    restore_dirty_reason: String(src.restore_dirty_reason || ''),
    broker_status: String(src.broker_status || 'ok'),
    queues,
    anomalies,
  };
}

export function hasQueueAnomalies(health) {
  const norm = normalizeQueueHealth(health);
  return norm.anomalies.length > 0 || norm.restore_dirty_paused || norm.status === 'degraded';
}

export function getQueueAnomalySeverity(health) {
  const norm = normalizeQueueHealth(health);
  if (norm.restore_dirty_paused) return 'error';
  for (const item of norm.anomalies) {
    if (CRITICAL_ANOMALY_CODES.has(item.code)) {
      return 'error';
    }
  }
  return 'warning';
}

export function getQueueStatusTag(queueInfo) {
  if (!queueInfo || typeof queueInfo !== 'object' || !queueInfo.enabled) {
    return null;
  }
  const status = String(queueInfo.status || 'healthy');
  if (status === 'healthy' || status === 'disabled') {
    return null;
  }
  if (status === 'zero_consumers') {
    return { color: 'red', key: 'queueStatusZeroConsumers' };
  }
  if (status === 'worker_offline') {
    return { color: 'red', key: 'queueStatusOffline' };
  }
  if (status === 'broker_error') {
    return { color: 'red', key: 'queueStatusBrokerError' };
  }
  if (status === 'restore_dirty_paused') {
    return { color: 'red', key: 'queueStatusRestoreDirtyPaused' };
  }
  if (status === 'restore_paused') {
    return { color: 'gold', key: 'queueStatusRestorePaused' };
  }
  if (status === 'stalled') {
    return { color: 'orange', key: 'queueStatusStalled' };
  }
  return null;
}

export function formatQueueAnomalyMessage(health, t, prefix = 'pages') {
  const norm = normalizeQueueHealth(health);
  const tr = (key, params) => t(`${prefix}.${key}`, params);

  if (norm.restore_dirty_paused && norm.anomalies.every((a) => a.code === 'restore_dirty_paused')) {
    return tr('queueAnomalyRestoreDirtyPaused', {
      reason: norm.restore_dirty_reason || tr('queueAnomalyRestoreDirtyFallback'),
    });
  }

  const parts = [];
  const seen = new Set();
  for (const item of norm.anomalies) {
    const code = String(item.code || '');
    const queue = String(item.queue || 'all');
    const dedupKey = `${code}:${queue}`;
    if (seen.has(dedupKey)) continue;
    seen.add(dedupKey);

    const labelKey = QUEUE_LABEL_I18N_KEY[queue] || 'queueLabelAll';
    const label = tr(labelKey);

    if (code === 'broker_error') {
      parts.push(tr('queueAnomalyBrokerError'));
    } else if (code === 'worker_offline') {
      parts.push(tr('queueAnomalyWorkerOffline', { label }));
    } else if (code === 'zero_consumers') {
      parts.push(tr('queueAnomalyZeroConsumers', {
        label,
        ready: Number(item.ready || 0),
        waiting: Number(item.waiting_db || 0),
      }));
    } else if (code === 'stalled') {
      parts.push(tr('queueAnomalyStalled', {
        label,
        ready: Number(item.ready || 0),
        waiting: Number(item.waiting_db || 0),
        streak: Number(item.stall_streak || 0),
      }));
    } else if (code === 'restore_dirty_paused') {
      parts.push(tr('queueAnomalyRestoreDirtyPaused', {
        reason: item.reason || norm.restore_dirty_reason || tr('queueAnomalyRestoreDirtyFallback'),
      }));
    }
  }

  if (!parts.length) {
    return '';
  }
  return tr('queueAnomalyBannerPrefix', { details: parts.join('；') });
}

export function shouldPollQueueHealth({
  activeMainTab,
  lastFetchedAt = 0,
  now = Date.now(),
  intervalMs = 30000,
  force = false,
} = {}) {
  if (activeMainTab !== 'task') {
    return false;
  }
  if (force || !lastFetchedAt) {
    return true;
  }
  return (now - lastFetchedAt) >= intervalMs;
}
