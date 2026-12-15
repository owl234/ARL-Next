/** @param {unknown} value */
export function isCompleteMcpKey(value) {
  return typeof value === 'string' && /^arl_mcp_[A-Za-z0-9_-]{32,}$/.test(value.trim());
}

/**
 * @param {string} selectedKeyId
 * @param {string | null} sessionToken
 * @param {Record<string, string>} keySecrets
 */
export function resolveMcpCredential(selectedKeyId, sessionToken, keySecrets) {
  if (selectedKeyId === 'current_session') return sessionToken || '';
  const value = keySecrets[selectedKeyId]?.trim() || '';
  return isCompleteMcpKey(value) ? value : '';
}

/**
 * @param {string} [scriptPath]
 * @param {{ pythonBin?: string }} [options]
 */
export function createStdioServerConfig(scriptPath = '~/Downloads/arl_mcp.py', options = {}) {
  const command = options?.pythonBin === 'python' ? 'python' : 'python3';
  const resolvedPath = (typeof scriptPath === 'string' && scriptPath.trim()) || '~/Downloads/arl_mcp.py';
  // MCP hosts spawn directly without a shell, so Python must expand '~'.
  return {
    command,
    args: ['-c', `import os, runpy; runpy.run_path(os.path.expanduser(${JSON.stringify(resolvedPath)}), run_name='__main__')`],
  };
}

/**
 * Generate client-specific configuration snippets for Streamable HTTP, SSE, or Stdio transports.
 * @param {{ client?: string, mode?: string, host?: string, token?: string, scriptPath?: string, pythonBin?: string }} params
 */
export function buildClientConfigSnippet({
  client = 'cursor',
  mode = 'http',
  host = '',
  token = '',
  scriptPath = '~/Downloads/arl_mcp.py',
  pythonBin = 'python3',
} = {}) {
  const resolvedHost = (host || '').replace(/\/+$/, '');
  const resolvedToken = token || '<YOUR_MCP_KEY>';
  const resolvedPath = (typeof scriptPath === 'string' && scriptPath.trim()) || '~/Downloads/arl_mcp.py';
  const pyCmd = pythonBin === 'python' ? 'python' : 'python3';

  if (client === 'artex') {
    if (mode === 'http') {
      return [
        '# ARTEX: 系统 -> MCP -> 添加 MCP (Streamable HTTP 推荐)',
        '名称 (name): arl-next',
        '传输方式 (transport): http',
        `远程 URL (url): ${resolvedHost}/mcp`,
        '跳过 TLS 证书校验 (insecure): 自签证书环境请勾选 ✓',
        '请求头 (每行 KEY=VALUE，亦支持 Token 或 X-API-Key):',
        `Authorization=Bearer ${resolvedToken}`,
      ].join('\n');
    }
    if (mode === 'sse') {
      return [
        '# ARTEX: 系统 -> MCP -> 添加 MCP (Legacy SSE)',
        '名称 (name): arl-next',
        '传输方式 (transport): sse',
        `远程 URL (url): ${resolvedHost}/mcp/sse`,
        '跳过 TLS 证书校验 (insecure): 自签证书环境请勾选 ✓',
        '请求头 (每行 KEY=VALUE，亦支持 Token 或 X-API-Key):',
        `Authorization=Bearer ${resolvedToken}`,
      ].join('\n');
    }
    // ARTEX 按空格拆分 Stdio args，直接填写不含空格的脚本绝对路径以避免参数截断；
    // ARTEX parseEnv 不会忽略含 "=" 的注释行，环境变量区仅保留可直接粘贴的 KEY=VALUE。
    const directScriptPath = resolvedPath.startsWith('~')
      ? '/绝对路径/arl_mcp.py'
      : resolvedPath;
    const pathWarning = /\s/.test(directScriptPath)
      ? '# 注意: ARTEX 按空格拆分参数，请将脚本移至不含空格的路径'
      : '';
    return [
      '# ARTEX: 系统 -> MCP -> 添加 MCP (Local Stdio)',
      '名称 (name): arl-next',
      '传输方式 (transport): stdio',
      `命令 (command): ${pyCmd}`,
      `参数 (args，路径请勿含空格): ${directScriptPath}`,
      ...(pathWarning ? [pathWarning] : []),
      '环境变量 (每行 KEY=VALUE；自签证书按需追加 ARL_CA_BUNDLE 或 ARL_TLS_VERIFY):',
      `ARL_HOST=${resolvedHost}`,
      `ARL_TOKEN=${resolvedToken}`,
    ].join('\n');
  }

  if (client === 'claude_code') {
    if (mode === 'http') {
      return `claude mcp add -s user --transport http arl-next "${resolvedHost}/mcp" --header "Authorization: Bearer ${resolvedToken}"`;
    }
    if (mode === 'sse') {
      return `claude mcp add -s user --transport sse arl-next "${resolvedHost}/mcp/sse" --header "Authorization: Bearer ${resolvedToken}"`;
    }
    const inlineRunner = `import os, runpy; runpy.run_path(os.path.expanduser(${JSON.stringify(resolvedPath)}), run_name='__main__')`;
    return `claude mcp add -s user arl-next -- ${pyCmd} -c ${JSON.stringify(inlineRunner)}`;
  }

  if (client === 'sdk_env') {
    return [
      `ARL_HOST=${resolvedHost}`,
      `ARL_TOKEN=${resolvedToken}`,
      `MCP_HTTP_URL=${resolvedHost}/mcp`,
      `MCP_SSE_URL=${resolvedHost}/mcp/sse`,
      `# Stdio runner: ${pyCmd} ${resolvedPath}`,
    ].join('\n');
  }

  if (mode === 'http') {
    return JSON.stringify({
      mcpServers: {
        'arl-next': {
          url: `${resolvedHost}/mcp`,
          headers: {
            Authorization: `Bearer ${resolvedToken}`,
          },
        },
      },
    }, null, 2);
  }

  if (mode === 'sse') {
    return JSON.stringify({
      mcpServers: {
        'arl-next': {
          url: `${resolvedHost}/mcp/sse`,
          headers: {
            Authorization: `Bearer ${resolvedToken}`,
          },
        },
      },
    }, null, 2);
  }

  return JSON.stringify({
    mcpServers: {
      'arl-next': createStdioServerConfig(resolvedPath, { pythonBin: pyCmd }),
    },
  }, null, 2);
}

export const MCP_TOOL_CATALOG = [
  { name: 'get_asset_profile', scope: 'asset:read', isWrite: false, category: 'recon' },
  { name: 'get_enterprise_profile', scope: 'asset:read', isWrite: false, category: 'recon' },
  { name: 'search_assets', scope: 'asset:read', isWrite: false, category: 'search' },
  { name: 'get_attack_surface_summary', scope: 'asset:read', isWrite: false, category: 'recon' },
  { name: 'list_enterprises', scope: 'asset:read', isWrite: false, category: 'discovery' },
  { name: 'get_task_status', scope: 'asset:read', isWrite: false, category: 'task' },
  { name: 'list_tasks', scope: 'asset:read', isWrite: false, category: 'discovery' },
  { name: 'list_asset_groups', scope: 'asset:read', isWrite: false, category: 'discovery' },
  { name: 'list_policies', scope: 'asset:read', isWrite: false, category: 'discovery' },
  { name: 'create_scan_task', scope: 'task:dispatch', isWrite: true, category: 'dispatch' },
  { name: 'stop_scan_task', scope: 'task:dispatch', isWrite: true, category: 'dispatch' },
];

/**
 * Evaluate effective availability of all 11 MCP tools under current policy and key scopes.
 * @param {{ toolSwitches?: Record<string, boolean>, keyScopes?: string[] | null, isSessionToken?: boolean }} params
 */
export function evaluateToolAccess({ toolSwitches = {}, keyScopes = null, isSessionToken = true } = {}) {
  const effectiveScopes = isSessionToken || !Array.isArray(keyScopes)
    ? ['asset:read', 'task:dispatch']
    : keyScopes;

  return MCP_TOOL_CATALOG.map((tool) => {
    const policyEnabled = Object.prototype.hasOwnProperty.call(toolSwitches, tool.name)
      ? Boolean(toolSwitches[tool.name])
      : !tool.isWrite;
    const scopeAllowed = effectiveScopes.includes(tool.scope);
    const allowed = policyEnabled && scopeAllowed;
    let reason = 'ok';
    if (!policyEnabled) reason = 'policy_disabled';
    else if (!scopeAllowed) reason = 'missing_scope';
    return {
      ...tool,
      policyEnabled,
      scopeAllowed,
      allowed,
      reason,
    };
  });
}

/**
 * Summarize evaluated MCP tool capabilities into read/write counts and block reasons.
 * @param {Array<{ name: string, scope: string, isWrite: boolean, allowed: boolean, reason: string }>} capabilities
 */
export function summarizeToolCapabilities(capabilities = []) {
  const list = Array.isArray(capabilities) ? capabilities : [];
  const readItems = list.filter(item => !item.isWrite);
  const writeItems = list.filter(item => item.isWrite);
  const missingScopes = [...new Set(
    list.filter(item => item.reason === 'missing_scope' && item.scope).map(item => item.scope)
  )];
  return {
    readItems,
    writeItems,
    readAllowed: readItems.filter(item => item.allowed).length,
    readTotal: readItems.length,
    writeAllowed: writeItems.filter(item => item.allowed).length,
    writeTotal: writeItems.length,
    missingScopes,
    hasMissingScope: missingScopes.length > 0,
    hasPolicyDisabled: list.some(item => item.reason === 'policy_disabled'),
  };
}

const OBJECT_ID_RE = /\b([a-fA-F0-9]{24})\b/;
const IPV4_RE = /^\d{1,3}(?:\.\d{1,3}){3}$/;

/**
 * Derive clickable ARL task/asset navigation targets from an MCP audit log record.
 * @param {{ tool_name?: string, target?: string, summary?: string, params_summary?: string }} record
 */
export function extractAuditPivot(record = {}) {
  const toolName = String(record?.tool_name || '');
  const target = String(record?.target || '').trim();
  const summary = String(record?.summary || '');
  const paramsSummary = String(record?.params_summary || '');

  let parsedParams = null;
  try {
    const parsed = JSON.parse(paramsSummary);
    if (parsed && typeof parsed === 'object') parsedParams = parsed;
  } catch {
    parsedParams = null;
  }

  const isObjectId = value => typeof value === 'string' && /^[a-fA-F0-9]{24}$/.test(value.trim());

  const extractFirstFilterToken = field => {
    const val = parsedParams?.filter?.[field];
    if (Array.isArray(val)) {
      const hit = val.find(item => typeof item === 'string' && item.trim());
      return hit ? hit.trim() : '';
    }
    return typeof val === 'string' ? val.trim() : '';
  };

  let scopeIdFromParams = parsedParams
    ? (isObjectId(parsedParams.scope_id) ? parsedParams.scope_id.trim() : '')
    : (paramsSummary.match(/"scope_id"\s*:\s*"([a-fA-F0-9]{24})"/)?.[1] || '');
  if (!scopeIdFromParams && toolName === 'scopesentry:get_project') {
    if (parsedParams && isObjectId(parsedParams.id)) {
      scopeIdFromParams = parsedParams.id.trim();
    } else if (isObjectId(target)) {
      scopeIdFromParams = target;
    } else if (!parsedParams) {
      scopeIdFromParams = paramsSummary.match(/"id"\s*:\s*"([a-fA-F0-9]{24})"/)?.[1] || '';
    }
  } else if (!scopeIdFromParams && toolName === 'scopesentry:list_assets') {
    if (parsedParams) {
      const projectToken = extractFirstFilterToken('project');
      if (isObjectId(projectToken)) {
        scopeIdFromParams = projectToken;
      }
    } else {
      scopeIdFromParams = paramsSummary.match(/"project"\s*:\s*(?:\[\s*)?"([a-fA-F0-9]{24})"/)?.[1] || '';
    }
  }

  let taskIdFromParams = parsedParams
    ? (isObjectId(parsedParams.task_id) ? parsedParams.task_id.trim() : '')
    : (paramsSummary.match(/"task_id"\s*:\s*"([a-fA-F0-9]{24})"/)?.[1] || '');
  if (!taskIdFromParams && toolName === 'scopesentry:list_assets') {
    if (parsedParams) {
      const taskToken = extractFirstFilterToken('task');
      if (isObjectId(taskToken)) {
        taskIdFromParams = taskToken;
      } else {
        const suffixMatch = taskToken.match(/\[([a-fA-F0-9]{24})\]\s*$/);
        if (suffixMatch) {
          taskIdFromParams = suffixMatch[1];
        }
      }
    } else {
      const rawTaskMatch = paramsSummary.match(/"task"\s*:\s*(?:\[\s*)?"(?:[^"\\]*\[)?([a-fA-F0-9]{24})\]?"/);
      if (rawTaskMatch) taskIdFromParams = rawTaskMatch[1];
    }
  }

  const TASK_SUMMARY_TOOLS = ['create_scan_task', 'stop_scan_task', 'get_task_status'];
  const TASK_TARGET_TOOLS = ['get_task_status', 'stop_scan_task', 'get_asset_profile', 'get_enterprise_profile'];

  let taskId = '';
  if (taskIdFromParams) {
    taskId = taskIdFromParams;
  } else if (
    OBJECT_ID_RE.test(target)
    && TASK_TARGET_TOOLS.includes(toolName)
    && target !== scopeIdFromParams
  ) {
    taskId = target.match(OBJECT_ID_RE)[1];
  } else if (TASK_SUMMARY_TOOLS.includes(toolName) && OBJECT_ID_RE.test(summary)) {
    taskId = summary.match(OBJECT_ID_RE)[1];
  }

  const groupIdFromParams = parsedParams
    ? (typeof parsedParams.group_id === 'string' && (parsedParams.group_id.trim() === 'unassigned' || isObjectId(parsedParams.group_id)) ? parsedParams.group_id.trim() : '')
    : (paramsSummary.match(/"group_id"\s*:\s*"(unassigned|[a-fA-F0-9]{24})"/)?.[1] || '');

  const rawScopeIdsFromParams = parsedParams
    ? (Array.isArray(parsedParams.scope_ids)
        ? parsedParams.scope_ids.filter(v => isObjectId(v)).map(v => v.trim())
        : (typeof parsedParams.scope_ids === 'string'
            ? parsedParams.scope_ids.split(/[\s,]+/).filter(v => isObjectId(v)).map(v => v.trim())
            : []))
    : ((paramsSummary.match(/"scope_ids"\s*:\s*"([a-fA-F0-9,\s]+)"/)?.[1] || '')
        .split(/[\s,]+/)
        .filter(v => isObjectId(v))
        .map(v => v.trim()));

  let assetQuery = null;
  if (
    scopeIdFromParams
    && [
      'search_assets',
      'list_asset_groups',
      'get_attack_surface_summary',
      'get_asset_profile',
      'scopesentry:get_project',
      'scopesentry:list_assets',
    ].includes(toolName)
  ) {
    assetQuery = { path: '/groupAssetsManagement/groupAssetsDetail', query: { scope_id: scopeIdFromParams, view: 'asm' } };
  } else if (groupIdFromParams && ['search_assets', 'get_attack_surface_summary'].includes(toolName)) {
    const q = { scope_mode: 'group', group_id: groupIdFromParams };
    if (toolName === 'search_assets' && parsedParams?.asset_type) {
      q.tab = parsedParams.asset_type === 'npoc_service' ? 'service' : parsedParams.asset_type;
    }
    assetQuery = { path: '/asset-search', query: q };
  } else if (rawScopeIdsFromParams.length > 0 && ['search_assets', 'get_attack_surface_summary'].includes(toolName)) {
    const q = { scope_mode: 'scope', scope_id: [...new Set(rawScopeIdsFromParams)].join(',') };
    if (toolName === 'search_assets' && parsedParams?.asset_type) {
      q.tab = parsedParams.asset_type === 'npoc_service' ? 'service' : parsedParams.asset_type;
    }
    assetQuery = { path: '/asset-search', query: q };
  } else if (toolName === 'list_asset_groups' || toolName === 'scopesentry:list_projects_data') {
    assetQuery = { path: '/group', query: target ? { name: target } : {} };
  } else if (toolName === 'list_tasks' || toolName === 'scopesentry:list_tasks') {
    assetQuery = { path: '/taskList', query: target ? { tab: 'task', target } : { tab: 'task' } };
  } else if (toolName === 'list_enterprises') {
    assetQuery = { path: '/taskList', query: target ? { tab: 'icp', target } : { tab: 'icp' } };
  } else if (target && !/^[a-fA-F0-9]{24}$/.test(target)) {
    if (toolName === 'get_asset_profile') {
      if (IPV4_RE.test(target)) {
        assetQuery = { path: '/asset-search', query: { tab: 'ip', ip: target } };
      } else {
        assetQuery = { path: '/asset-search', query: { tab: 'site', site: target } };
      }
    } else if (toolName === 'search_assets') {
      const supportedTabs = ['site', 'domain', 'ip', 'vuln', 'service', 'fileleak', 'wih', 'url', 'cert', 'npoc_service'];
      let assetType = 'site';
      if (parsedParams && supportedTabs.includes(parsedParams.asset_type)) {
        assetType = parsedParams.asset_type;
      } else {
        const match = paramsSummary.match(/"asset_type"\s*:\s*"(site|domain|ip|vuln|service|fileleak|wih|url|cert|npoc_service)"/);
        if (match) assetType = match[1];
      }
      if (assetType === 'npoc_service') {
        // AssetSearch.vue 已将 npoc_service 归并至统一 service 页签（使用 service_name + sources=npoc，不识别 scheme）
        assetQuery = { path: '/asset-search', query: { tab: 'service', service_name: target, sources: 'npoc' } };
      } else {
        const fieldMap = {
          site: 'site',
          domain: 'domain',
          ip: 'ip',
          vuln: 'vul_name',
          service: 'service_name',
          fileleak: 'url',
          wih: 'content',
          url: 'url',
          cert: 'ip',
        };
        const searchTab = Object.prototype.hasOwnProperty.call(fieldMap, assetType)
          ? assetType
          : 'site';
        assetQuery = { path: '/asset-search', query: { tab: searchTab, [fieldMap[searchTab] || 'site']: target } };
      }
    } else if (toolName === 'get_enterprise_profile' && target.includes('.')) {
      assetQuery = { path: '/asset-search', query: { tab: 'site', site: target } };
    }
  }

  return {
    taskRoute: taskId ? { path: '/taskList/taskDetail', query: { task_id: taskId } } : null,
    taskId,
    assetRoute: assetQuery,
  };
}
