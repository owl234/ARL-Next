import { i18n } from '../i18n/index.js';

const pageText = (...args) => i18n.global.t(...args);

export const DEFAULT_ENTERPRISE_THEME_COLOR = '#0F6CBD';
export const THEME_PALETTE_VERSION_KEY = 'arl_theme_palette_version';
export const CURRENT_THEME_PALETTE_VERSION = '3';

export const ENTERPRISE_THEME_PRESETS = [
  { key: '#0F6CBD', labelKey: 'layout.blue', swatchClass: 'theme-blue' },
  { key: '#038387', labelKey: 'layout.cyan', swatchClass: 'theme-cyan' },
  { key: '#107C10', labelKey: 'layout.green', swatchClass: 'theme-green' },
  { key: '#CA5010', labelKey: 'layout.orange', swatchClass: 'theme-orange' },
  { key: '#5B5FC7', labelKey: 'layout.iris', swatchClass: 'theme-iris' },
];

export const LEGACY_THEME_COLOR_MAP = {
  // v1 多巴胺预设 → Fluent 2 企业明朗色
  '#fa541c': '#0F6CBD',
  '#1890ff': '#0F6CBD',
  '#00bcd4': '#038387',
  '#52c41a': '#107C10',
  '#eb2f96': '#5B5FC7',
  // v2 深暗色板 → Fluent 2 明朗微软色
  '#1d4ed8': '#0F6CBD',
  '#0f766e': '#038387',
  '#15803d': '#107C10',
  '#b45309': '#CA5010',
  '#475569': '#5B5FC7',
};

// Fluent 2 Dark 模式前景色提亮映射（保证在 #292929 炭灰卡片上对比度 >= 4.5:1）
export const DARK_ACCENT_COLOR_MAP = {
  '#0f6cbd': '#479EF5',
  '#038387': '#4FD1D5',
  '#107c10': '#54B054',
  '#ca5010': '#F08A5D',
  '#5b5fc7': '#8B8FF5',
};

export const DARK_ACCENT_HOVER_MAP = {
  '#0f6cbd': '#62ABF5',
  '#038387': '#72DCDF',
  '#107c10': '#73C473',
  '#ca5010': '#F4A37F',
  '#5b5fc7': '#A5A8F8',
};

const liftChannelForDark = (value, ratio = 0.44) => Math.min(255, Math.round(value + (255 - value) * ratio));

const liftColorForDark = (color, ratio = 0.44, fallback = '#479EF5') => {
  const normalized = String(color || '').trim().toLowerCase();
  const hexMatch = normalized.match(/^#([0-9a-f]{6})$/);
  if (hexMatch) {
    const hex = hexMatch[1];
    const r = liftChannelForDark(parseInt(hex.slice(0, 2), 16), ratio);
    const g = liftChannelForDark(parseInt(hex.slice(2, 4), 16), ratio);
    const b = liftChannelForDark(parseInt(hex.slice(4, 6), 16), ratio);
    return `#${[r, g, b].map((n) => n.toString(16).padStart(2, '0')).join('')}`;
  }
  const rgbMatch = normalized.match(/^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$/);
  if (rgbMatch) {
    const r = liftChannelForDark(Number(rgbMatch[1]), ratio);
    const g = liftChannelForDark(Number(rgbMatch[2]), ratio);
    const b = liftChannelForDark(Number(rgbMatch[3]), ratio);
    return `rgb(${r}, ${g}, ${b})`;
  }
  return fallback;
};

export const resolveDarkAccentColor = (color) => {
  const normalized = String(color || '').trim().toLowerCase();
  if (DARK_ACCENT_COLOR_MAP[normalized]) return DARK_ACCENT_COLOR_MAP[normalized];
  return liftColorForDark(normalized, 0.44, '#479EF5');
};

export const resolveDarkAccentHoverColor = (color) => {
  const normalized = String(color || '').trim().toLowerCase();
  if (DARK_ACCENT_HOVER_MAP[normalized]) return DARK_ACCENT_HOVER_MAP[normalized];
  return liftColorForDark(normalized, 0.56, '#62ABF5');
};

/**
 * 解析并平滑迁移本地保存的主题色：
 * - 新浏览器默认落入商务深海蓝 (#1D4ED8)
 * - 存量浏览器仅做一次性迁移（通过 THEME_PALETTE_VERSION_KEY 控制）：
 *   将旧版多巴胺预设色与旧默认火山橙映射为对应企业稳重色，保留自定义壁纸提取的 rgb(...) 颜色
 * - 存储不可用时安全回落默认企业蓝
 */
export const resolveInitialThemeColor = (storage = globalThis.localStorage) => {
  try {
    if (!storage || typeof storage.getItem !== 'function') {
      return DEFAULT_ENTERPRISE_THEME_COLOR;
    }
    const savedColor = storage.getItem('themeColor');
    const savedVersion = storage.getItem(THEME_PALETTE_VERSION_KEY);

    if (!savedColor || !savedColor.trim()) {
      try {
        storage.setItem('themeColor', DEFAULT_ENTERPRISE_THEME_COLOR);
        storage.setItem(THEME_PALETTE_VERSION_KEY, CURRENT_THEME_PALETTE_VERSION);
      } catch (e) {}
      return DEFAULT_ENTERPRISE_THEME_COLOR;
    }

    const trimmed = savedColor.trim();
    if (savedVersion !== CURRENT_THEME_PALETTE_VERSION) {
      const normalized = trimmed.toLowerCase();
      const mapped = LEGACY_THEME_COLOR_MAP[normalized];
      const nextColor = mapped || trimmed;
      try {
        if (mapped) {
          storage.setItem('themeColor', mapped);
        }
        storage.setItem(THEME_PALETTE_VERSION_KEY, CURRENT_THEME_PALETTE_VERSION);
      } catch (e) {}
      return nextColor;
    }

    return trimmed;
  } catch (e) {
    return DEFAULT_ENTERPRISE_THEME_COLOR;
  }
};

/**
 * 提取图片的主色调，内置超时与降级保护，避免解析挂死
 * @param {string} imageSrc - 图片的 Base64 或 URL
 * @param {number} timeoutMs - 超时时间（毫秒）
 * @returns {Promise<string>} 返回 RGB 颜色字符串，例如 "rgb(255, 0, 0)"
 */
export const extractDominantColor = (imageSrc, timeoutMs = 2500) => {
  return new Promise((resolve) => {
    const fallbackColor = DEFAULT_ENTERPRISE_THEME_COLOR;
    let isSettled = false;

    const timer = setTimeout(() => {
      if (!isSettled) {
        isSettled = true;
        resolve(fallbackColor);
      }
    }, timeoutMs);

    const img = new Image();
    img.crossOrigin = 'Anonymous';

    img.onload = () => {
      if (isSettled) return;
      isSettled = true;
      clearTimeout(timer);

      try {
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d');
        if (!ctx) return resolve(fallbackColor);

        // 为了性能，将图片缩小到 50x50 来提取颜色
        const width = 50;
        const height = 50;
        canvas.width = width;
        canvas.height = height;

        ctx.drawImage(img, 0, 0, width, height);

        let data;
        try {
          data = ctx.getImageData(0, 0, width, height).data;
        } catch (e) {
          return resolve(fallbackColor);
        }

        let r = 0, g = 0, b = 0;
        let count = 0;

        for (let i = 0; i < data.length; i += 4) {
          const red = data[i];
          const green = data[i + 1];
          const blue = data[i + 2];
          const alpha = data[i + 3];

          // 忽略透明度过低的像素
          if (alpha < 128) continue;

          // 忽略偏白或偏黑的像素，因为它们通常不适合作为主题色
          const brightness = (red * 299 + green * 587 + blue * 114) / 1000;
          if (brightness < 30 || brightness > 220) continue;

          r += red;
          g += green;
          b += blue;
          count++;
        }

        if (count === 0) {
          return resolve(fallbackColor);
        }

        r = Math.floor(r / count);
        g = Math.floor(g / count);
        b = Math.floor(b / count);

        // 为了确保颜色不会太浅，进行简单的亮度控制
        const finalBrightness = (r * 299 + g * 587 + b * 114) / 1000;
        if (finalBrightness > 200) {
          r = Math.max(0, r - 30);
          g = Math.max(0, g - 30);
          b = Math.max(0, b - 30);
        }

        resolve(`rgb(${r}, ${g}, ${b})`);
      } catch (e) {
        resolve(fallbackColor);
      }
    };

    img.onerror = () => {
      if (!isSettled) {
        isSettled = true;
        clearTimeout(timer);
        resolve(fallbackColor);
      }
    };

    img.src = imageSrc;
  });
};

/**
 * 将 File 对象进行高清智能压缩并转换为 Base64。
 * 限制最大分辨率为 1920x1080 并采用 WebP (降级 JPEG) 编码，
 * 从根源上杜绝超大高清壁纸（动辄数十 MB Base64）塞满 DOM 节点与 IndexedDB 导致浏览器主线程和 GPU 假死。
 */
export const processImageToBase64 = (file, maxWidth = 1920, maxHeight = 1080, quality = 0.85) => {
  return new Promise((resolve, reject) => {
    if (!file || !file.type || !file.type.startsWith('image/')) {
      return reject(new Error(pageText('pages.selectAValidImageFile')));
    }

    let objectUrl = null;
    try {
      objectUrl = URL.createObjectURL(file);
    } catch (e) {
      return reject(new Error(pageText('pages.failedToCreateATemporaryImageUrl') + (e.message || pageText('tasks.unknownError'))));
    }

    const cleanup = () => {
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
      }
    };

    const img = new Image();
    img.onload = () => {
      cleanup();
      try {
        let width = img.width;
        let height = img.height;

        // 若分辨率超出限制，等比例收缩至高清边界之内
        if (width > maxWidth || height > maxHeight) {
          const ratio = Math.min(maxWidth / width, maxHeight / height);
          width = Math.round(width * ratio);
          height = Math.round(height * ratio);
        }

        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          return reject(new Error(pageText('pages.failedToCreateACanvas2dContext')));
        }

        ctx.drawImage(img, 0, 0, width, height);

        // 优先使用 WebP 编码，压缩比极高且色彩失真极小
        try {
          const webpData = canvas.toDataURL('image/webp', quality);
          if (webpData.startsWith('data:image/webp')) {
            return resolve(webpData);
          }
        } catch (err) {
          // 不支持 webp 则平滑降级
        }

        resolve(canvas.toDataURL('image/jpeg', quality));
      } catch (err) {
        reject(new Error(pageText('pages.failedToProcessImage') + (err.message || pageText('tasks.unknownError'))));
      }
    };

    img.onerror = () => {
      cleanup();
      reject(new Error(pageText('pages.failedToDecodeImageCheckThatTheFileIs')));
    };

    img.src = objectUrl;
  });
};

/**
 * 封装 IndexedDB 操作，用于存储不受 5MB 限制的高清背景图
 */
export const dbHelper = {
  dbName: 'arl-next-theme-db',
  storeName: 'settings',
  init() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(this.dbName, 1);
      req.onupgradeneeded = (e) => {
        const db = e.target.result;
        if (!db.objectStoreNames.contains(this.storeName)) {
          db.createObjectStore(this.storeName);
        }
      };
      req.onsuccess = (e) => resolve(e.target.result);
      req.onerror = (e) => reject(e.target.error);
    });
  },
  async get(key) {
    const db = await this.init();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(this.storeName, 'readonly');
      const store = tx.objectStore(this.storeName);
      const req = store.get(key);
      req.onsuccess = (e) => resolve(e.target.result);
      req.onerror = (e) => reject(e.target.error);
    });
  },
  async set(key, value) {
    const db = await this.init();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(this.storeName, 'readwrite');
      const store = tx.objectStore(this.storeName);
      const req = store.put(value, key);
      req.onsuccess = () => resolve();
      req.onerror = (e) => reject(e.target.error);
    });
  },
  async remove(key) {
    const db = await this.init();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(this.storeName, 'readwrite');
      const store = tx.objectStore(this.storeName);
      const req = store.delete(key);
      req.onsuccess = () => resolve();
      req.onerror = (e) => reject(e.target.error);
    });
  },
  async clear() {
    try {
      const db = await this.init();
      return new Promise((resolve, reject) => {
        const tx = db.transaction(this.storeName, 'readwrite');
        const store = tx.objectStore(this.storeName);
        const req = store.clear();
        req.onsuccess = () => resolve();
        req.onerror = (e) => reject(e.target.error);
      });
    } catch (e) {
      console.warn('dbHelper.clear failed:', e);
    }
  }
};
