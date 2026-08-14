const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

function read(relativePath) {
  return fs.readFileSync(path.join(__dirname, '..', relativePath), 'utf8')
}

test('手机首页角色入口纵向排列且医生入口具有完整边界', () => {
  const styles = read('miniprogram/pages/home/index.wxss')
  const roles = styles.match(/\.home__roles\s*\{[\s\S]*?\}/)

  assert.ok(roles, '缺少首页角色入口样式')
  assert.match(roles[0], /display:\s*flex/)
  assert.match(roles[0], /flex-direction:\s*column/)
  assert.doesNotMatch(roles[0], /grid-template-columns/)
  assert.match(
    styles,
    /\.home__roles\s+\.secondary-button\s*\{[\s\S]*?border:\s*1rpx\s+solid\s+#1677c9/i,
  )
})

test('手机首页将介绍与操作分组并使用剩余高度拉开纵向层次', () => {
  const markup = read('miniprogram/pages/home/index.wxml')
  const styles = read('miniprogram/pages/home/index.wxss')
  const body = styles.match(/\.home__body\s*\{[\s\S]*?\}/)

  assert.match(markup, /class="home__intro"/)
  assert.match(markup, /class="home__actions"/)
  assert.ok(body, '缺少首页主体样式')
  assert.match(body[0], /justify-content:\s*space-between/)
  assert.doesNotMatch(body[0], /justify-content:\s*flex-start/)
  assert.match(body[0], /gap:\s*\d+rpx/)
})

test('手机首页让主叙事明显下沉以缩短中部空白', () => {
  const styles = read('miniprogram/pages/home/index.wxss')
  const brandGap = styles.match(/\.home__intro\s+\.eyebrow\s*\{[\s\S]*?\}/)

  assert.ok(brandGap, '缺少首页品牌与主标题之间的局部间距')
  assert.match(brandGap[0], /margin-bottom:\s*240rpx/)
})

test('今日接诊使用单层页头和全宽患者记录行', () => {
  const markup = read('miniprogram/pages/doctor-queue/index.wxml')
  const styles = read('miniprogram/pages/doctor-queue/index.wxss')
  const queueRowTag = markup.match(/<(\w+)[^>]*class="queue-row /)
  const exitTag = markup.match(/<(\w+)[^>]*class="doctor-queue__exit"/)

  assert.doesNotMatch(markup, /class="doctor-bar"/)
  assert.ok(queueRowTag, '缺少患者记录行')
  assert.equal(queueRowTag[1], 'view')
  assert.ok(exitTag, '缺少退出医生端入口')
  assert.equal(exitTag[1], 'view')
  assert.match(
    styles,
    /\.doctor-queue__filters\s+button\s*\{[^}]*flex:\s*1/,
  )
  assert.match(
    styles,
    /\.doctor-queue__utility\s*\{[^}]*width:\s*100%/,
  )
  assert.match(
    styles,
    /\.doctor-queue__list\s*\{[^}]*width:\s*100%/,
  )
  assert.match(
    styles,
    /\.doctor-queue__exit\s*\{[^}]*width:\s*160rpx[^}]*margin-left:\s*auto[^}]*margin-right:\s*0[^}]*text-align:\s*right/,
  )
  assert.match(
    styles,
    /\.queue-row\s*\{[^}]*width:\s*100%/,
  )
})
