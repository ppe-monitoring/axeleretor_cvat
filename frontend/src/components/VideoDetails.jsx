import { useState } from 'react'
import Button from './Button'
import Card from './Card'
import { fmtDateTime } from '../api/adapters'
import { fmtDuration, fmtSize } from '../utils/video'

function CopyButton({ text, label = 'Копировать' }) {
  const [done, setDone] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setDone(true)
      setTimeout(() => setDone(false), 1500)
    } catch { /* буфер обмена недоступен (не localhost и не https) */ }
  }
  return <Button variant="secondary" onClick={copy}>{done ? 'Скопировано' : label}</Button>
}

const pre = 'overflow-x-auto rounded-lg bg-ink p-3 text-[12px] leading-relaxed text-white'

/** Просмотр загруженного видео и готовые параметры для ML-модуля. */
export default function VideoDetails({ video: v, camera }) {
  const isMock = v.file?.startsWith('mock:')
  const params = [
    ['video_id', v.id],
    ['camera_id', v.camera ?? '—'],
    ['frame_width', v.width ?? '—'],
    ['frame_height', v.height ?? '—'],
    ['fps', v.fps ? Math.round(v.fps * 100) / 100 : '—'],
    ['frame_count', v.frame_count ?? '—'],
  ]
  const event = JSON.stringify({
    event_id: `video${v.id}-t1-f0`,
    camera_id: v.camera ?? 1,
    video_id: v.id,
    track_id: 1,
    frame_number: 0,
    timestamp: new Date().toISOString(),
    frame_width: v.width,
    frame_height: v.height,
    model_version: 'yolov8n-ppe-0.3',
    bbox: [185.2, 40.1, 410.7, 520.3],
    violations: [{ code: 'NO_HELMET', confidence: 0.91 }],
  }, null, 2)
  const summary = JSON.stringify({ camera: v.camera ?? 1, people_checked: 12, violators: 2 }, null, 2)

  return (
    <>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {[
          ['Файл', v.original_name],
          ['Камера', camera?.name ?? 'не указана'],
          ['Размер', fmtSize(v.size_bytes)],
          ['Длительность', fmtDuration(v.duration_sec)],
          ['Загружено', fmtDateTime(v.uploaded_at)],
        ].map(([k, val]) => (
          <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="break-all">{val}</dd></div>
        ))}
      </dl>

      {isMock ? (
        <p className="rounded-lg bg-risk-mid-bg p-3 text-risk-mid-fg">В демо-режиме видео не воспроизводится.</p>
      ) : (
        <video src={v.file} controls preload="metadata" className="w-full rounded-lg bg-ink-800" />
      )}

      <Card title="Параметры для ML">
        <table className="w-full text-left">
          <tbody>
            {params.map(([k, val]) => (
              <tr key={k} className="border-t border-line first:border-t-0">
                <td className="py-1.5 pr-3 font-mono text-[13px] text-muted">{k}</td>
                <td className="py-1.5 font-mono">{val}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[13px] text-muted">
          Время события = начало видео + frame_number / fps. Чтобы события попали «на сегодня» и появились на дашборде,
          задайте начало как «сейчас минус длительность видео».
        </p>
      </Card>

      <Card title="POST /api/violations/ (пример события)">
        <pre className={pre}>{event}</pre>
        <div className="mt-2"><CopyButton text={event} /></div>
      </Card>

      <Card title="POST /api/summaries/ (чтобы камера была «ML онлайн»)">
        <pre className={pre}>{summary}</pre>
        <div className="mt-2"><CopyButton text={summary} /></div>
        <p className="mt-2 text-[13px] text-muted">Если на сервере задан ML_API_KEY, добавьте заголовок X-API-Key.</p>
      </Card>
    </>
  )
}
