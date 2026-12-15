/**
 * 站点时间线笔记前端工具：URL 标准化（与后端 site_note_service.normalize_site_key 保持一致）与列表摘要原地同步。
 */

const DEFAULT_PORTS = {
  'http:': '80',
  'https:': '443',
};

export function normalizeSiteKey(rawUrl) {
  if (typeof rawUrl !== 'string') return '';
  const text = rawUrl.trim();
  if (!text) return '';

  try {
    const parsed = new URL(text);
    const protocol = (parsed.protocol || '').toLowerCase();
    if (protocol === 'http:' || protocol === 'https:') {
      const host = (parsed.hostname || '').toLowerCase();
      if (!host) return text.replace(/\/+$/, '').toLowerCase();
      const port = parsed.port && parsed.port !== DEFAULT_PORTS[protocol] ? `:${parsed.port}` : '';
      let path = parsed.pathname || '';
      if (path === '/') {
        path = '';
      } else if (path.endsWith('/')) {
        path = path.replace(/\/+$/, '');
      }
      const search = parsed.search || '';
      return `${protocol}//${host}${port}${path}${search}`;
    }
  } catch {
    // 非标准 URL 回退到保守小写去尾斜杠
  }

  return text.replace(/\/+$/, '').toLowerCase();
}

export function formatNoteShortTime(rawTime) {
  if (!rawTime) return '';
  const str = String(rawTime).trim();
  // YYYY-MM-DD HH:MM:SS -> MM-DD HH:MM
  const match = str.match(/^\d{4}-(\d{2}-\d{2})\s+(\d{2}:\d{2})/);
  if (match) {
    return `${match[1]} ${match[2]}`;
  }
  return str.slice(0, 16);
}

export function applySiteNoteSummaryToList(list, siteKey, summary) {
  if (!Array.isArray(list) || !siteKey || !summary) return false;
  const targetKey = normalizeSiteKey(siteKey);
  if (!targetKey) return false;
  let touched = false;
  for (const row of list) {
    if (!row || typeof row !== 'object') continue;
    const rowKey = row.site_key ? normalizeSiteKey(row.site_key) : normalizeSiteKey(row.site || row.url || '');
    if (rowKey && rowKey === targetKey) {
      row.site_key = targetKey;
      row.note_count = Number(summary.note_count || 0);
      row.latest_note = summary.latest_note || '';
      row.latest_note_at = summary.latest_note_at || '';
      row.latest_note_by = summary.latest_note_by || '';
      touched = true;
    }
  }
  return touched;
}

export function applyBatchNoteSummariesToList(list, summariesMap) {
  if (!Array.isArray(list) || !summariesMap || typeof summariesMap !== 'object') return false;
  let touched = false;
  for (const [key, summary] of Object.entries(summariesMap)) {
    if (applySiteNoteSummaryToList(list, key, summary)) {
      touched = true;
    }
  }
  return touched;
}

export function deduplicateSiteUrls(rawSites) {
  const out = [];
  const seen = new Set();
  for (const item of rawSites || []) {
    if (typeof item !== 'string') continue;
    const cleaned = item.trim();
    const key = normalizeSiteKey(cleaned);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push({ key, site: cleaned });
  }
  return out;
}
