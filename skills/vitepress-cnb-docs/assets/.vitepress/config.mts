import { defineConfig } from 'vitepress'

export default defineConfig({
  srcDir: 'sdoc',
  lang: 'zh-CN',
  title: '__SITE_TITLE__',
  description: '__SITE_DESCRIPTION__',
  themeConfig: {
    nav: [
      { text: '首页', link: '/' }
    ],
    sidebar: [],
    search: {
      provider: 'local'
    }
  }
})
