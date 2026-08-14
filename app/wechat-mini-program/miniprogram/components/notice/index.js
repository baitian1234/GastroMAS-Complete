Component({
  properties: {
    tone: {
      type: String,
      value: 'info',
    },
    title: {
      type: String,
      value: '',
    },
  },
  data: {
    symbol: 'i',
  },
  observers: {
    tone(value) {
      const symbols = { info: 'i', warning: '!', risk: '!', success: '✓' }
      this.setData({ symbol: symbols[value] || 'i' })
    },
  },
})
