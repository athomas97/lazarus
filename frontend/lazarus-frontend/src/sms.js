const GSM_BASIC = "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
const GSM_EXTENDED = "\f^{}\\[~]|€"

export function smsBudget(text) {
  const message = text.trim()
  let used = 0
  for (const char of message) {
    if (GSM_BASIC.includes(char)) used += 1
    else if (GSM_EXTENDED.includes(char)) used += 2
    else return { used: message.length, limit: 70, over: message.length > 70 }
  }
  return { used, limit: 160, over: used > 160 }
}

export function smsBudgetLabel({ used, limit, over }) {
  return '' + used + ' / ' + limit + ' SMS units' + (over ? ' · Shorten to one text' : '')
}

export function normalizeSmsDraft(text) {
  return text.replace(/[’‘]/g, "'").replace(/[“”]/g, '"').replace(/[–—]/g, '-').replace(/\u00a0/g, ' ')
}
