"""反检测脚本：隐藏 Playwright/自动化特征。

以 add_init_script 方式在每个页面/iframe 加载前注入。
注意：这是对抗性措施，不能保证 100% 绕过所有检测，仅降低被识别概率。
"""
from __future__ import annotations

STEALTH_JS = r"""
(() => {
  try {
    // 1) 隐藏 webdriver 标志
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined, configurable: true });

    // 2) 伪造 plugins（真实浏览器有一组插件）
    if (!navigator.plugins || navigator.plugins.length === 0) {
      Object.defineProperty(navigator, 'plugins', {
        get: () => {
          const arr = [
            { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer' },
            { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai' },
            { name: 'Native Client', filename: 'internal-nacl-plugin' }
          ];
          arr.item = i => arr[i];
          arr.namedItem = n => arr.find(p => p.name === n) || null;
          return arr;
        },
        configurable: true
      });
    }

    // 3) 伪造 languages
    Object.defineProperty(navigator, 'languages', {
      get: () => ['zh-CN', 'zh', 'en-US', 'en'], configurable: true
    });

    // 4) 伪造 chrome runtime（无头浏览器缺失）
    if (!window.chrome) {
      window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {} };
    }
    if (window.chrome && !window.chrome.runtime) {
      window.chrome.runtime = {};
    }

    // 5) 隐藏 CDP 调试特征（Function.toString 不再暴露注入痕迹）
    const originalToString = Function.prototype.toString;
    Function.prototype.toString = function () {
      if (this === Function.prototype.toString) return 'function toString() { [native code] }';
      if (this === Object.defineProperty) return 'function defineProperty() { [native code] }';
      return originalToString.call(this);
    };

    // 6) 修正权限查询（通知权限在自动化环境下常返回 denied）
    const origQuery = window.navigator.permissions && window.navigator.permissions.query;
    if (origQuery) {
      window.navigator.permissions.query = function (params) {
        if (params && params.name === 'notifications') {
          return Promise.resolve({ state: Notification.permission });
        }
        return origQuery.apply(this, arguments);
      };
    }

    // 7) 伪造屏幕属性（部分检测用外屏/内屏差判断无头）
    if (window.screen && screen.width === 0) {
      Object.defineProperty(screen, 'width', { get: () => 1920, configurable: true });
      Object.defineProperty(screen, 'height', { get: () => 1080, configurable: true });
    }

    // 8) 模拟真实的 window.outerWidth/outerHeight（无头下可能为 0）
    if (window.outerWidth === 0) {
      Object.defineProperty(window, 'outerWidth', { get: () => window.innerWidth + 16, configurable: true });
      Object.defineProperty(window, 'outerHeight', { get: () => window.innerHeight + 88, configurable: true });
    }
  } catch (e) { /* 静默失败，不影响页面 */ }
})();
"""
