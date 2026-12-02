export const ACCEPT = 'video/*,.mp4,.m4v,.mov,.avi,.mkv,.webm'
const EXT = /\.(mp4|m4v|mov|avi|mkv|webm)$/i
const WARN_BYTES = 500 * 1024 * 1024

/** { error } — загружать нельзя; { warning } — можно, но стоит предупредить. */
export function validateVideoFile(file) {
  if (!file.size) return { error: 'Файл пустой' }
  if (!file.type.startsWith('video/') && !EXT.test(file.name)) {
    return { error: 'Нужен видеофайл (mp4, avi, mov, mkv, webm)' }
  }
  if (file.size > WARN_BYTES) {
    return { warning: 'Файл больше 500 МБ: загрузка и перемотка кадров будут медленными. Для теста хватит ролика на 10–60 секунд.' }
  }
  return {}
}

export function fmtSize(bytes) {
  if (bytes == null) return '—'
  if (bytes < 1024) return `${bytes} Б`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(0)} КБ`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1).replace('.', ',')} МБ`
  return `${(bytes / 1024 ** 3).toFixed(2).replace('.', ',')} ГБ`
}

export function fmtDuration(sec) {
  if (sec == null) return '—'
  const s = Math.round(sec)
  const m = Math.floor(s / 60)
  return m ? `${m} мин ${s % 60} с` : `${s} с`
}
