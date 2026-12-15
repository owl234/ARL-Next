<template>
  <a-config-provider :theme="currentTheme" :locale="componentLocale">
    <div :style="{ 
      '--arl-theme-color': currentPrimaryColor,
      color: isDarkMode ? 'rgba(255, 255, 255, 0.85)' : 'rgba(0, 0, 0, 0.85)' 
    }" style="width: 100%; height: 100%; transition: all 0.3s; min-height: 100vh;">
      <div :class="{ 'glass-overlay': currentBgImage }" style="width: 100%; height: 100%; min-height: 100vh;">
        <router-view></router-view>
      </div>
    </div>
  </a-config-provider>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch, watchEffect } from 'vue';
import { theme } from 'ant-design-vue';
import zhCN from 'ant-design-vue/es/locale/zh_CN';
import enUS from 'ant-design-vue/es/locale/en_US';
import ruRU from 'ant-design-vue/es/locale/ru_RU';
import { useI18n } from 'vue-i18n';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import 'dayjs/locale/en';
import 'dayjs/locale/ru';
import { dbHelper, DEFAULT_ENTERPRISE_THEME_COLOR, resolveInitialThemeColor } from '@/utils/theme';

const { locale } = useI18n({ useScope: 'global' });
const localeOptions = {
  'zh-CN': { components: zhCN, date: 'zh-cn' },
  'en-US': { components: enUS, date: 'en' },
  'ru-RU': { components: ruRU, date: 'ru' },
};
const activeLocale = computed(() => localeOptions[locale.value] || localeOptions['zh-CN']);
const componentLocale = computed(() => activeLocale.value.components);
watch(activeLocale, value => dayjs.locale(value.date), { immediate: true });

// 默认采用企业沉稳深海蓝，若浏览器已有有效记录则通过迁移解析器平滑加载
const currentPrimaryColor = ref(DEFAULT_ENTERPRISE_THEME_COLOR); 
const isDarkMode = ref(false);
const currentBgImage = ref('');


const updateGlobalCssVariables = () => {
  const root = document.documentElement;
  const isDark = isDarkMode.value;
  const hasBg = !!currentBgImage.value;
  
  root.style.setProperty('--arl-theme-color', currentPrimaryColor.value);
  root.style.setProperty('--arl-primary-color', currentPrimaryColor.value);
  root.style.setProperty(
    '--arl-theme-text',
    isDark
      ? 'color-mix(in srgb, var(--arl-theme-color) 52%, #ffffff)'
      : 'var(--arl-theme-color)'
  );

  const cleanHex = currentPrimaryColor.value.replace('#', '');
  if (cleanHex.length === 6) {
    const r = parseInt(cleanHex.substring(0, 2), 16);
    const g = parseInt(cleanHex.substring(2, 4), 16);
    const b = parseInt(cleanHex.substring(4, 6), 16);
    root.style.setProperty('--arl-theme-color-rgb', `${r}, ${g}, ${b}`);
  }

  root.style.setProperty('--arl-primary-bg', 'color-mix(in srgb, var(--arl-theme-color) 10%, transparent)');
  root.style.setProperty('--arl-primary-border', 'color-mix(in srgb, var(--arl-theme-color) 28%, transparent)');
  root.style.setProperty('--arl-primary-light', 'color-mix(in srgb, var(--arl-theme-color) 65%, #ffffff)');
  root.style.setProperty('--arl-theme-soft-bg', isDark ? 'color-mix(in srgb, var(--arl-theme-color) 20%, transparent)' : 'color-mix(in srgb, var(--arl-theme-color) 10%, #ffffff)');
  root.style.setProperty('--arl-theme-soft-border', isDark ? 'color-mix(in srgb, var(--arl-theme-color) 40%, transparent)' : 'color-mix(in srgb, var(--arl-theme-color) 24%, transparent)');
  root.style.setProperty('--arl-font-mono', "'SFMono-Regular', 'JetBrains Mono', 'Fira Code', Menlo, Monaco, Consolas, 'Courier New', monospace");
  root.style.setProperty('--arl-bg-hover', isDark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(0, 0, 0, 0.035)');
  root.style.setProperty('--arl-bg-subtle', isDark ? 'rgba(255, 255, 255, 0.04)' : 'rgba(0, 0, 0, 0.024)');
  root.style.setProperty('--arl-terminal-bg', isDark ? '#141414' : '#1E1E1E');
  root.style.setProperty('--arl-terminal-border', isDark ? '#383838' : '#333333');
  root.style.setProperty('--arl-terminal-text', '#EAEAEA');
  root.style.setProperty('--arl-bg-sticky', isDark ? (hasBg ? 'rgba(36, 36, 36, 0.90)' : '#242424') : (hasBg ? 'rgba(255, 255, 255, 0.92)' : '#FFFFFF'));
  root.style.setProperty('--arl-bg-sticky-header', isDark ? (hasBg ? 'rgba(43, 43, 43, 0.92)' : '#2B2B2B') : (hasBg ? 'rgba(250, 249, 248, 0.94)' : '#FAF9F8'));
  root.style.setProperty('--arl-bg-light', isDark ? (hasBg ? 'rgba(51, 51, 51, 0.55)' : '#333333') : (hasBg ? 'rgba(245, 245, 245, 0.55)' : '#F5F5F5'));
  root.style.setProperty('--arl-bg-white', isDark ? (hasBg ? 'rgba(41, 41, 41, 0.65)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.65)' : '#FFFFFF'));
  root.style.setProperty('--arl-bg-card', isDark ? (hasBg ? 'rgba(41, 41, 41, 0.84)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.88)' : '#FFFFFF'));
  root.style.setProperty('--arl-card-bg', isDark ? (hasBg ? 'rgba(41, 41, 41, 0.84)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.88)' : '#FFFFFF'));
  root.style.setProperty('--arl-bg-container', isDark ? (hasBg ? 'rgba(41, 41, 41, 0.84)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.88)' : '#FFFFFF'));
  root.style.setProperty('--arl-bg-subcard', isDark ? (hasBg ? 'rgba(51, 51, 51, 0.78)' : '#333333') : (hasBg ? 'rgba(245, 245, 245, 0.88)' : '#F5F5F5'));
  root.style.setProperty('--arl-bg-layout', isDark ? (hasBg ? 'rgba(31, 31, 31, 0.45)' : '#1F1F1F') : (hasBg ? 'rgba(250, 249, 248, 0.40)' : '#FAF9F8'));
  root.style.setProperty('--arl-border-color', isDark ? (hasBg ? 'rgba(255, 255, 255, 0.14)' : '#3D3D3D') : (hasBg ? 'rgba(0, 0, 0, 0.10)' : '#E6E6E6'));
  root.style.setProperty('--arl-border-hover', isDark ? '#525252' : '#D1D1D1');
  root.style.setProperty('--arl-text-color', isDark ? '#F5F5F5' : '#242424');
  root.style.setProperty('--arl-text-secondary', isDark ? '#ADADAD' : '#616161');
  root.style.setProperty('--arl-text-muted', isDark ? '#8A8A8A' : '#707070');
  
  if (isDark) {
    document.body.classList.add('dark-mode');
  } else {
    document.body.classList.remove('dark-mode');
  }
};

watchEffect(() => {
  updateGlobalCssVariables();
});

const handleThemeChange = (e) => {
  currentPrimaryColor.value = e.detail;
};

const handleDarkModeChange = (e) => {
  isDarkMode.value = e.detail;
  document.body.style.backgroundColor = e.detail ? '#1F1F1F' : '#FAF9F8';
  document.documentElement.style.backgroundColor = e.detail ? '#1F1F1F' : '#FAF9F8';
};

const handleBgImageChange = (e) => {
  currentBgImage.value = e.detail;
  if (e.detail) {
    document.body.style.backgroundImage = `url(${e.detail})`;
    document.body.style.backgroundSize = 'cover';
    document.body.style.backgroundPosition = 'center';
    document.body.style.backgroundAttachment = 'fixed';
    document.body.classList.add('has-bg-image');
    document.documentElement.classList.add('has-bg-image');
  } else {
    document.body.style.backgroundImage = 'none';
    document.body.classList.remove('has-bg-image');
    document.documentElement.classList.remove('has-bg-image');
  }
};

const currentTheme = computed(() => {
  const isDark = isDarkMode.value;
  const hasBg = !!currentBgImage.value;
  
  return {
    algorithm: isDark ? theme.darkAlgorithm : theme.defaultAlgorithm,
    token: { 
      colorBgBase: isDark ? (hasBg ? 'rgba(41, 41, 41, 0.84)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.86)' : '#FFFFFF'),
      colorBgLayout: isDark ? (hasBg ? 'rgba(31, 31, 31, 0.48)' : '#1F1F1F') : (hasBg ? 'rgba(250, 249, 248, 0.45)' : '#FAF9F8'),
      colorPrimary: currentPrimaryColor.value, 
      colorLink: currentPrimaryColor.value, 
      colorLinkHover: currentPrimaryColor.value, 
      colorLinkActive: currentPrimaryColor.value, 
      colorInfo: currentPrimaryColor.value,
      colorSuccess: isDark ? '#54B054' : '#107C10',
      colorWarning: isDark ? '#F2C94C' : '#D89000',
      colorError: isDark ? '#F1707B' : '#C50F1F',
      colorBgContainer: isDark ? (hasBg ? 'rgba(41, 41, 41, 0.6)' : '#292929') : (hasBg ? 'rgba(255, 255, 255, 0.6)' : '#FFFFFF'),
      colorBgElevated: isDark ? (hasBg ? 'rgba(51, 51, 51, 0.72)' : '#333333') : (hasBg ? 'rgba(255, 255, 255, 0.75)' : '#FFFFFF'),
      colorBorder: isDark ? (hasBg ? 'rgba(255, 255, 255, 0.16)' : '#3D3D3D') : (hasBg ? 'rgba(0, 0, 0, 0.12)' : '#E0E0E0'),
      colorBorderSecondary: isDark ? '#333333' : '#F0F0F0',
      colorTextBase: isDark ? '#F5F5F5' : '#242424',
      borderRadius: 8 
    }
  };
});

onMounted(() => {
  currentPrimaryColor.value = resolveInitialThemeColor();

  const savedDarkMode = localStorage.getItem('darkMode');
  if (savedDarkMode === 'true') {
    isDarkMode.value = true;
  }
  
  // 应急逃生与安全自愈机制：URL 携带 reset_bg=1 时静默抹除本地背景缓存
  const urlParams = new URLSearchParams(window.location.search);
  const hashParams = new URLSearchParams(window.location.hash.includes('?') ? window.location.hash.split('?')[1] : '');
  const shouldResetBg = urlParams.get('reset_bg') === '1' || hashParams.get('reset_bg') === '1';

  if (shouldResetBg) {
    dbHelper.remove('bgImage').catch(() => {});
    dbHelper.clear().catch(() => {});
    currentBgImage.value = '';
    document.body.style.backgroundImage = 'none';
    document.body.classList.remove('has-bg-image');
    document.documentElement.classList.remove('has-bg-image');
    document.body.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
    document.documentElement.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
    try {
      const cleanUrl = window.location.href.replace(/[?&]reset_bg=1/, '');
      window.history.replaceState({}, document.title, cleanUrl);
    } catch (e) {}
  } else {
    dbHelper.get('bgImage').then((savedBgImage) => {
      if (savedBgImage) {
        currentBgImage.value = savedBgImage;
        requestAnimationFrame(() => {
          document.body.style.backgroundImage = `url(${savedBgImage})`;
          document.body.style.backgroundSize = 'cover';
          document.body.style.backgroundPosition = 'center';
          document.body.style.backgroundAttachment = 'fixed';
          document.body.classList.add('has-bg-image');
          document.documentElement.classList.add('has-bg-image');
        });
      } else {
        document.body.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
        document.documentElement.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
      }
    }).catch(() => {
      document.body.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
      document.documentElement.style.backgroundColor = isDarkMode.value ? '#1F1F1F' : '#FAF9F8';
    });
  }
  
  window.addEventListener('theme-changed', handleThemeChange);
  window.addEventListener('dark-mode-changed', handleDarkModeChange);
  window.addEventListener('bg-image-changed', handleBgImageChange);
});

onUnmounted(() => {
  window.removeEventListener('theme-changed', handleThemeChange);
  window.removeEventListener('dark-mode-changed', handleDarkModeChange);
  window.removeEventListener('bg-image-changed', handleBgImageChange);
});
</script>

<style>
/* 清除浏览器默认的内外边距 */
html, body {
  margin: 0;
  padding: 0;
  width: 100%;
  min-height: 100vh;
  /* 将背景底色统一刷成动态变量，避免边缘有白边或刷新闪烁 */
  background-color: var(--arl-bg-layout, #FAF9F8);
}

html.has-bg-image, body.has-bg-image {
  background-color: transparent !important;
}

/* 让 Vue 的挂载根节点也 100% 撑满 */
#app {
  width: 100%;
  min-height: 100vh;
  max-width: none !important; /* 强行覆盖可能遗留的 max-width */
  padding: 0 !important;      /* 强行覆盖可能遗留的 padding */
}

/* 全局修复：让没有 href 的 <a> 伪链接也能继承并跟随主题色动态变化 */
a:not([href]) {
  color: v-bind('currentPrimaryColor');
  cursor: pointer;
  transition: color 0.3s, opacity 0.3s;
}
a:not([href]):hover {
  color: v-bind('currentPrimaryColor');
  opacity: 0.8;
}

/* 毛玻璃遮罩层 */
.glass-overlay {
  backdrop-filter: blur(8px);
  background-color: v-bind('isDarkMode ? "rgba(0, 0, 0, 0.4)" : "rgba(255, 255, 255, 0.3)"');
  transition: all 0.3s;
}

body.ui-hidden .glass-overlay {
  background-color: transparent !important;
  backdrop-filter: none !important;
}

/* 隐藏 UI 时禁止滚动，防止出现下方白底空白 */
body.ui-hidden {
  overflow: hidden !important;
}
body.ui-hidden #app {
  height: 100vh !important;
  overflow: hidden !important;
}

/* 强制让 Ant Design 布局组件背景透明，避免遮挡 body 背景 */
body.has-bg-image .ant-layout,
body.has-bg-image .ant-layout-content,
body.has-bg-image .ant-layout-sider,
body.has-bg-image .ant-menu,
body.has-bg-image .ant-menu-sub {
  background: transparent !important;
  background-color: transparent !important;
}

/* 始终覆盖 Ant Design 的暗色菜单默认深蓝背景，以继承我们自定义的 Slate 黑/蓝系背景 */
.ant-menu-dark,
.ant-menu.ant-menu-dark,
.ant-menu-dark .ant-menu-sub {
  background: transparent !important;
  background-color: transparent !important;
}

/* 自定义背景模式下的容器透明度适配：
   由于外层 .glass-overlay 已提供全局毛玻璃模糊层，内部组件无需在细粒度元素上重复堆叠 backdrop-filter。
   严禁对 .ant-table、.ant-table-tbody > tr > td、.ant-card 等递归追加 backdrop-filter，
   否则当表格渲染数百条资产数据时会导致 GPU 离屏渲染管道雪崩并直接卡死页面。
*/
body.has-bg-image .ant-card,
body.has-bg-image .ant-tabs-nav {
  background: var(--arl-bg-white) !important;
}

body.has-bg-image .ant-table-wrapper,
body.has-bg-image .ant-table {
  background: transparent !important;
}

body.has-bg-image .ant-table-thead > tr > th,
body.has-bg-image .ant-table-sticky-holder {
  background: var(--arl-bg-sticky-header) !important;
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
}

body.has-bg-image .ant-table-tbody > tr > td {
  background: transparent !important;
}

/* 浮层弹窗保留独立的毛玻璃层次感 */
body.has-bg-image .ant-modal-content,
body.has-bg-image .ant-drawer-content {
  background: var(--arl-bg-white) !important;
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

body.has-bg-image .ant-modal-header,
body.has-bg-image .ant-modal-footer,
body.has-bg-image .ant-drawer-header,
body.has-bg-image .ant-drawer-footer {
  background: transparent !important;
  background-color: transparent !important;
  border-color: var(--arl-border-color) !important;
}

/* ========================================================
   暗黑模式优化 (纯暗黑 & 沉浸式通用)
   ======================================================== */
body.dark-mode .ant-card {
  border: 1px solid var(--arl-border-color) !important;
  box-shadow: none !important;
}

body.dark-mode .ant-card-head {
  border-bottom: 1px solid var(--arl-border-color) !important;
}

body:not(.has-bg-image).dark-mode .ant-table-thead > tr > th {
  background: #2B2B2B !important;
  border-bottom: 1px solid var(--arl-border-color) !important;
  color: #F5F5F5 !important;
}

body.dark-mode .ant-table-tbody > tr > td {
  border-bottom: 1px solid var(--arl-border-color) !important;
}

body.dark-mode .ant-table-tbody > tr:hover > td {
  background: #333333 !important;
}

/* 分页组件在暗黑模式下的边框和背景优化 */
body.dark-mode .ant-pagination-item {
  background: transparent !important;
  border-color: var(--arl-border-color) !important;
}
body.dark-mode .ant-pagination-item-active {
  background: var(--arl-theme-color) !important;
  border-color: var(--arl-theme-color) !important;
}
body.dark-mode .ant-pagination-item-active a {
  color: #fff !important;
}
body.dark-mode .ant-pagination-prev .ant-pagination-item-link,
body.dark-mode .ant-pagination-next .ant-pagination-item-link {
  background: transparent !important;
  border-color: var(--arl-border-color) !important;
  color: rgba(255, 255, 255, 0.65) !important;
}

body.has-bg-image .ant-modal-title,
body.has-bg-image .ant-drawer-title,
body.has-bg-image .ant-modal-close {
  color: var(--arl-text-color) !important;
  background: transparent !important;
}


</style>
