import { describe, expect, it } from 'vitest'
import indexHtml from '../../index.html?raw'
import favicon from '../../public/favicon.svg?raw'

describe('网页品牌资源', () => {
  it('使用医院主色 favicon 并在页面中显式引用', () => {
    expect(indexHtml).toContain('href="/favicon.svg"')
    expect(favicon.toLowerCase()).toContain('#1677c9')
    expect(favicon.toLowerCase()).not.toContain('#863bff')
  })
})
