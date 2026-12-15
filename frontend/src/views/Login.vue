<template>
  <div class="login-page" :class="{ 'is-dark': isDarkMode }">
    <div class="login-ambient" aria-hidden="true">
      <span class="login-orb login-orb-primary"></span>
      <span class="login-orb login-orb-secondary"></span>
    </div>

    <header class="login-topbar">
      <a-tooltip :title="themeToggleLabel" placement="bottom">
        <a-button
          type="text"
          class="login-theme-toggle"
          :aria-label="themeToggleLabel"
          @click="toggleDarkMode"
        >
          <svg
            v-if="isDarkMode"
            class="login-theme-icon"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2" />
            <path d="M12 20v2" />
            <path d="m4.93 4.93 1.41 1.41" />
            <path d="m17.66 17.66 1.41 1.41" />
            <path d="M2 12h2" />
            <path d="M20 12h2" />
            <path d="m6.34 17.66-1.41 1.41" />
            <path d="m19.07 4.93-1.41 1.41" />
          </svg>
          <svg
            v-else
            class="login-theme-icon"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
          </svg>
        </a-button>
      </a-tooltip>
      <LanguageSwitcher class="login-lang-switcher" />
    </header>

    <main class="login-main">
      <section class="login-card">
        <div class="login-brand">
          <div class="login-brand-badge" aria-hidden="true">
            <DeploymentUnitOutlined class="login-brand-icon" />
          </div>
          <h1 class="login-brand-title">ARL-Next</h1>
          <p class="login-brand-subtitle">{{ t('login.subtitle') }}</p>
        </div>

        <a-alert
          v-if="feedbackBanner"
          class="login-feedback-alert"
          :type="feedbackBanner.type"
          :message="feedbackBanner.message"
          show-icon
          role="alert"
        />

        <a-form
          ref="formRef"
          :model="formState"
          layout="vertical"
          :label-wrap="true"
          :required-mark="false"
          class="login-form"
          @finish="onFinish"
          @finishFailed="validationFailed = true"
          @submit.prevent
        >
          <a-form-item
            :label="t('login.username')"
            name="username"
            :rules="[{ required: true, whitespace: true, message: t('login.usernameRequired') }]"
          >
            <a-input
              ref="usernameInputRef"
              v-model:value="formState.username"
              name="username"
              autocomplete="username"
              allow-clear
              size="large"
              :placeholder="t('login.usernamePlaceholder')"
              @update:value="handleFieldInput"
              @keydown.enter.prevent="handleUsernameEnter"
            >
              <template #prefix>
                <UserOutlined class="login-input-icon" />
              </template>
            </a-input>
          </a-form-item>

          <a-form-item
            :label="t('login.password')"
            name="password"
            :rules="[{ required: true, message: t('login.passwordRequired') }]"
          >
            <a-input-password
              ref="passwordInputRef"
              v-model:value="formState.password"
              name="password"
              autocomplete="current-password"
              size="large"
              :placeholder="t('login.passwordPlaceholder')"
              @update:value="handleFieldInput"
              @keydown="handlePasswordKeyEvent"
              @keyup="handlePasswordKeyEvent"
              @blur="capsLockOn = false"
            >
              <template #prefix>
                <LockOutlined class="login-input-icon" />
              </template>
            </a-input-password>
            <div v-if="capsLockOn" class="login-capslock-hint" role="status">
              <ExclamationCircleOutlined class="login-capslock-icon" />
              <span>{{ t('login.capsLockOn') }}</span>
            </div>
          </a-form-item>

          <a-form-item class="login-submit-item">
            <a-button
              type="primary"
              html-type="submit"
              block
              size="large"
              :loading="loading"
              :disabled="retrySeconds > 0"
              class="login-submit-btn"
            >
              {{ submitButtonText }}
            </a-button>
          </a-form-item>
        </a-form>
      </section>
    </main>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import request from '../utils/request';
import { message } from 'ant-design-vue';
import {
  DeploymentUnitOutlined,
  ExclamationCircleOutlined,
  LockOutlined,
  UserOutlined,
} from '@ant-design/icons-vue';
import LanguageSwitcher from '@/components/LanguageSwitcher.vue';
import {
  parseRetryAfterSeconds,
  persistLoginSession,
  readInitialUsername,
  sanitizeRedirectPath,
} from '@/utils/loginHelpers';

const { t, locale } = useI18n({ useScope: 'global' });
const router = useRouter();
const route = useRoute();
const loading = ref(false);
const formRef = ref();
const usernameInputRef = ref();
const passwordInputRef = ref();
const validationFailed = ref(false);
const capsLockOn = ref(false);
const retrySeconds = ref(0);
const readStoredDarkMode = () => {
  try {
    return localStorage.getItem('darkMode') === 'true';
  } catch {
    return typeof document !== 'undefined' && Boolean(document.body?.classList?.contains('dark-mode'));
  }
};
const isDarkMode = ref(readStoredDarkMode());
const feedbackState = ref(null);

let retryTimer = null;

const clearRetryTimer = () => {
  if (retryTimer !== null) {
    clearInterval(retryTimer);
    retryTimer = null;
  }
};

const startRetryCountdown = (seconds) => {
  clearRetryTimer();
  if (!seconds || seconds <= 0) {
    retrySeconds.value = 0;
    return;
  }
  retrySeconds.value = seconds;
  retryTimer = setInterval(() => {
    if (retrySeconds.value <= 1) {
      retrySeconds.value = 0;
      clearRetryTimer();
    } else {
      retrySeconds.value -= 1;
    }
  }, 1000);
};

// 校验结果由组件缓存，切换语言后重新校验已提交的表单。
watch(locale, () => {
  if (validationFailed.value) formRef.value?.validateFields().catch(() => {});
}, { flush: 'post' });

const formState = reactive({
  username: readInitialUsername(),
  password: '',
});

const safeRedirectTarget = computed(() => sanitizeRedirectPath(route.query?.redirect, '/'));
const hasCustomRedirect = computed(() => {
  const raw = route.query?.redirect;
  return Boolean(raw) && safeRedirectTarget.value !== '/';
});

const themeToggleLabel = computed(() => (
  isDarkMode.value ? t('login.switchToLight') : t('login.switchToDark')
));

const submitButtonText = computed(() => (
  retrySeconds.value > 0
    ? t('login.retryAfterButton', { seconds: retrySeconds.value })
    : t('login.signIn')
));

const feedbackBanner = computed(() => {
  const state = feedbackState.value;
  if (state) {
    if (state.kind === 'invalidCredentials') {
      return { type: 'error', message: t('login.invalidCredentials') };
    }
    if (state.kind === 'rateLimited') {
      return {
        type: 'error',
        message: retrySeconds.value > 0
          ? t('login.rateLimitedCountdown', { seconds: retrySeconds.value })
          : t('login.rateLimited'),
      };
    }
    if (state.kind === 'failed') {
      return {
        type: 'error',
        message: t('login.failed', { reason: state.reason || t('common.unknownError') }),
      };
    }
    if (state.kind === 'networkError') {
      return { type: 'error', message: t('login.networkError') };
    }
  }

  if (route.query?.reason === 'expired') {
    return {
      type: 'warning',
      message: hasCustomRedirect.value
        ? t('login.sessionExpiredRedirectNotice')
        : t('login.sessionExpiredNotice'),
    };
  }

  return null;
});

const focusInput = (targetRef, selectAll = false) => {
  nextTick(() => {
    const component = targetRef.value;
    if (!component) return;
    const nativeInput = component.input || component.$el?.querySelector?.('input');
    if (nativeInput && typeof nativeInput.focus === 'function') {
      nativeInput.focus();
      if (selectAll && typeof nativeInput.select === 'function') {
        nativeInput.select();
      }
    } else if (typeof component.focus === 'function') {
      component.focus();
    }
  });
};

const handleFieldInput = () => {
  if (feedbackState.value && !(feedbackState.value.kind === 'rateLimited' && retrySeconds.value > 0)) {
    feedbackState.value = null;
  }
};

const handleUsernameEnter = () => {
  if (!formState.username.trim()) {
    formRef.value?.validateFields(['username']).catch(() => {
      validationFailed.value = true;
    });
    focusInput(usernameInputRef);
    return;
  }
  if (!formState.password) {
    focusInput(passwordInputRef);
    return;
  }
  formRef.value?.validateFields().then(onFinish).catch(() => {
    validationFailed.value = true;
  });
};

const handlePasswordKeyEvent = (event) => {
  if (event && typeof event.getModifierState === 'function') {
    capsLockOn.value = event.getModifierState('CapsLock');
  }
};

const syncDarkModeFromStorage = () => {
  isDarkMode.value = readStoredDarkMode();
};

const handleDarkModeEvent = (event) => {
  isDarkMode.value = Boolean(event?.detail);
};

const toggleDarkMode = () => {
  const next = !isDarkMode.value;
  isDarkMode.value = next;
  try {
    localStorage.setItem('darkMode', next ? 'true' : 'false');
  } catch {
    // 忽略本地存储写入异常
  }
  window.dispatchEvent(new CustomEvent('dark-mode-changed', { detail: next }));
};

onMounted(() => {
  syncDarkModeFromStorage();
  window.addEventListener('dark-mode-changed', handleDarkModeEvent);
  if (formState.username.trim()) {
    focusInput(passwordInputRef);
  } else {
    focusInput(usernameInputRef);
  }
});

onUnmounted(() => {
  clearRetryTimer();
  window.removeEventListener('dark-mode-changed', handleDarkModeEvent);
});

const onFinish = async (values) => {
  if (loading.value || retrySeconds.value > 0) return;
  loading.value = true;
  feedbackState.value = null;
  try {
    const submittedUsername = typeof values.username === 'string' ? values.username.trim() : '';
    const loginRes = await request.post('/api/user/login', {
      username: submittedUsername,
      password: values.password,
    });

    if (loginRes.code === 200) {
      clearRetryTimer();
      retrySeconds.value = 0;
      persistLoginSession(localStorage, {
        token: loginRes.data.token,
        username: loginRes.data?.username || submittedUsername,
      });
      message.success(t('login.success'));
      router.push(safeRedirectTarget.value);
    } else if (loginRes.code === 401) {
      feedbackState.value = { kind: 'invalidCredentials' };
      focusInput(passwordInputRef, true);
    } else {
      feedbackState.value = { kind: 'failed', reason: loginRes.message || '' };
    }
  } catch (error) {
    console.error('登录请求抛出异常:', error.message);
    if (error.response?.status === 429) {
      const retryAfter = parseRetryAfterSeconds(error);
      feedbackState.value = { kind: 'rateLimited' };
      startRetryCountdown(retryAfter);
    } else if (error.message !== '未登录或 Token 失效') {
      feedbackState.value = { kind: 'networkError' };
    }
  } finally {
    loading.value = false;
  }
};
</script>

<style scoped>
.login-page {
  position: relative;
  min-height: 100vh;
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 72px 16px 32px;
  box-sizing: border-box;
  overflow: hidden;
  background: linear-gradient(
    145deg,
    #f7f9fc 0%,
    color-mix(in srgb, var(--arl-theme-color) 5%, #f2f5fa) 52%,
    #eef2f8 100%
  );
  transition: background 0.3s ease;
}

.login-page.is-dark {
  background: linear-gradient(
    145deg,
    #161920 0%,
    color-mix(in srgb, var(--arl-theme-color) 7%, #14171e) 55%,
    #101319 100%
  );
}

:global(body.has-bg-image) .login-page {
  background: transparent;
}

.login-ambient {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

:global(body.has-bg-image) .login-ambient {
  display: none;
}

.login-orb {
  position: absolute;
  border-radius: 50%;
  filter: blur(88px);
  opacity: 0.65;
  transition: background 0.35s ease, opacity 0.35s ease;
}

.login-orb-primary {
  width: 440px;
  height: 440px;
  top: -120px;
  left: 50%;
  transform: translateX(-62%);
  background: color-mix(in srgb, var(--arl-theme-color) 16%, transparent);
}

.login-orb-secondary {
  width: 380px;
  height: 380px;
  bottom: -140px;
  right: 12%;
  background: color-mix(in srgb, var(--arl-theme-color) 10%, rgba(148, 163, 184, 0.24));
}

.login-page.is-dark .login-orb {
  opacity: 0.45;
}

.login-page.is-dark .login-orb-secondary {
  background: color-mix(in srgb, var(--arl-theme-color) 9%, rgba(51, 65, 85, 0.32));
}

.login-topbar {
  position: fixed;
  top: 20px;
  right: 24px;
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 8px;
}

.login-theme-toggle {
  width: 34px;
  height: 34px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  color: var(--arl-text-secondary);
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid rgba(15, 23, 42, 0.08);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  transition: color 0.2s ease, background-color 0.2s ease, border-color 0.2s ease;
}

.login-theme-toggle:hover {
  color: var(--arl-text-color);
  background: rgba(255, 255, 255, 0.94);
  border-color: color-mix(in srgb, var(--arl-theme-color) 32%, rgba(15, 23, 42, 0.1));
}

.login-page.is-dark .login-theme-toggle {
  color: rgba(255, 255, 255, 0.72);
  background: rgba(30, 34, 43, 0.72);
  border-color: rgba(255, 255, 255, 0.1);
}

.login-page.is-dark .login-theme-toggle:hover {
  color: rgba(255, 255, 255, 0.94);
  background: rgba(40, 46, 58, 0.9);
  border-color: color-mix(in srgb, var(--arl-theme-color) 40%, rgba(255, 255, 255, 0.14));
}

.login-theme-icon {
  width: 17px;
  height: 17px;
  display: block;
}

.login-lang-switcher :deep(.ant-select-selector) {
  border-radius: 10px !important;
  background: rgba(255, 255, 255, 0.72) !important;
  border-color: rgba(15, 23, 42, 0.08) !important;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}

.login-page.is-dark .login-lang-switcher :deep(.ant-select-selector) {
  background: rgba(30, 34, 43, 0.72) !important;
  border-color: rgba(255, 255, 255, 0.1) !important;
}

.login-main {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 408px;
}

.login-card {
  width: 100%;
  padding: 36px 36px 30px;
  box-sizing: border-box;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(15, 23, 42, 0.06);
  box-shadow:
    0 18px 44px -16px rgba(15, 23, 42, 0.12),
    0 2px 8px -2px rgba(15, 23, 42, 0.04);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  transition: background-color 0.3s ease, border-color 0.3s ease, box-shadow 0.3s ease;
}

.login-page.is-dark .login-card {
  background: rgba(25, 29, 37, 0.86);
  border-color: rgba(255, 255, 255, 0.08);
  box-shadow:
    0 24px 56px -18px rgba(0, 0, 0, 0.58),
    0 2px 8px rgba(0, 0, 0, 0.24);
}

:global(body.has-bg-image) .login-card {
  background: rgba(255, 255, 255, 0.82);
}

:global(body.has-bg-image.dark-mode) .login-card {
  background: rgba(20, 24, 31, 0.78);
}

.login-brand {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  margin-bottom: 26px;
}

.login-brand-badge {
  width: 50px;
  height: 50px;
  border-radius: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--arl-theme-color) 11%, transparent);
  border: 1px solid color-mix(in srgb, var(--arl-theme-color) 20%, transparent);
  margin-bottom: 14px;
}

.login-brand-icon {
  font-size: 24px;
  color: var(--arl-theme-color);
}

.login-brand-title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -0.3px;
  color: var(--arl-text-color);
}

.login-brand-subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--arl-text-secondary);
}

.login-feedback-alert {
  margin-bottom: 18px;
  border-radius: 10px;
}

.login-form :deep(.ant-form-item) {
  margin-bottom: 18px;
}

.login-form :deep(.ant-form-item-label) {
  padding-bottom: 6px;
}

.login-form :deep(.ant-form-item-label > label) {
  font-size: 13px;
  font-weight: 500;
  color: var(--arl-text-color);
}

.login-form :deep(.ant-input-affix-wrapper) {
  border-radius: 10px;
  padding: 8px 12px;
  transition: border-color 0.2s ease, box-shadow 0.2s ease, background-color 0.2s ease;
}

.login-form :deep(.ant-input-affix-wrapper:focus-within),
.login-form :deep(.ant-input-affix-wrapper-focused) {
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--arl-theme-color) 14%, transparent);
}

.login-input-icon {
  color: var(--arl-text-secondary);
  font-size: 15px;
  margin-right: 4px;
}

.login-capslock-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  font-size: 12px;
  color: #d97706;
}

.login-page.is-dark .login-capslock-hint {
  color: #fbbf24;
}

.login-capslock-icon {
  font-size: 13px;
}

.login-submit-item {
  margin-top: 26px;
  margin-bottom: 0 !important;
}

.login-submit-btn {
  height: 44px;
  border-radius: 10px;
  font-size: 15px;
  font-weight: 500;
  letter-spacing: 0.2px;
  box-shadow: 0 8px 20px -8px color-mix(in srgb, var(--arl-theme-color) 62%, transparent);
  transition: transform 0.15s ease, box-shadow 0.2s ease, opacity 0.2s ease;
}

.login-submit-btn:not(:disabled):hover {
  box-shadow: 0 10px 24px -8px color-mix(in srgb, var(--arl-theme-color) 72%, transparent);
}

@media (max-width: 520px) {
  .login-topbar {
    top: 14px;
    right: 16px;
  }

  .login-card {
    padding: 28px 22px 24px;
    border-radius: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .login-page,
  .login-orb,
  .login-theme-toggle,
  .login-card,
  .login-submit-btn,
  .login-form :deep(.ant-input-affix-wrapper) {
    transition: none;
  }
}
</style>
