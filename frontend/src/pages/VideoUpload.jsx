import { useRef, useState } from 'react'
import PageHeader from '../components/PageHeader'
import Card from '../components/Card'
import Button from '../components/Button'
import DataTable from '../components/DataTable'
import Drawer from '../components/Drawer'
import VideoDetails from '../components/VideoDetails'
import { SelectField } from '../components/Field'
import { useCameras, useDeleteVideo, useUploadVideo, useVideos, useZones } from '../api/hooks'
import { parseApiError } from '../api/client'
import { fmtDateTime } from '../api/adapters'
import { ACCEPT, fmtDuration, fmtSize, validateVideoFile } from '../utils/video'

function uploadErrorText(err) {
  if (err?.name === 'AbortError') return 'Загрузка отменена.'
  if (err?.status === 413) return 'Файл слишком большой для сервера (413). Увеличьте client_max_body_size в Nginx.'
  const p = parseApiError(err)
  return p.fields.file ?? p.fields.camera ?? p.message
}

export default function VideoUpload() {
  const cams = useCameras()
  const zones = useZones()
  const videos = useVideos()
  const upload = useUploadVideo()
  const del = useDeleteVideo()

  const [file, setFile] = useState(null)
  const [camera, setCamera] = useState('')
  const [progress, setProgress] = useState(null) // { loaded, total } пока идёт передача
  const [message, setMessage] = useState({ type: '', text: '' })
  const [selected, setSelected] = useState(null) // видео для панели «Параметры для ML»
  const [dragOver, setDragOver] = useState(false)
  const inputRef = useRef(null)
  const abortRef = useRef(null)

  const busy = upload.isPending
  const check = file ? validateVideoFile(file) : {}
  const camerasById = Object.fromEntries((cams.data ?? []).map((c) => [c.id, c]))
  const chosen = cams.data?.find((c) => String(c.id) === camera)
  // событиям ML нужна активная зона камеры хотя бы с одним обязательным СИЗ
  const zoneIssue = chosen && zones.data
    && !zones.data.some((z) => z.camera === chosen.id && z.is_active && z.rules.some((r) => r.is_active))

  function pick(f) {
    setFile(f)
    setMessage({ type: '', text: '' })
  }

  function start() {
    if (!file || check.error) return
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setMessage({ type: '', text: '' })
    setProgress({ loaded: 0, total: file.size })
    upload.mutate(
      { file, camera, signal: ctrl.signal, onProgress: (loaded, total) => setProgress({ loaded, total }) },
      {
        onSuccess: (video) => {
          setMessage({ type: 'ok', text: `Видео «${video.original_name}» загружено, ID ${video.id}.` })
          setSelected(video)
          setFile(null)
          if (inputRef.current) inputRef.current.value = ''
        },
        onError: (err) => setMessage({ type: 'error', text: uploadErrorText(err) }),
        onSettled: () => { setProgress(null); abortRef.current = null },
      },
    )
  }

  function remove(v) {
    if (window.confirm(`Удалить запись о видео «${v.original_name}»? Нарушения сохранятся, но потеряют привязку к видео и стоп-кадры.`)) {
      del.mutate(v.id)
    }
  }

  const pct = progress && progress.total ? Math.min(100, Math.floor((progress.loaded / progress.total) * 100)) : 0

  const columns = [
    { key: 'id', header: 'ID', render: (v) => `#${v.id}` },
    { key: 'name', header: 'Файл', render: (v) => <span className="break-all">{v.original_name}</span> },
    { key: 'camera', header: 'Камера', render: (v) => camerasById[v.camera]?.name ?? '—' },
    { key: 'size', header: 'Размер', render: (v) => fmtSize(v.size_bytes) },
    { key: 'duration', header: 'Длительность', render: (v) => fmtDuration(v.duration_sec) },
    { key: 'res', header: 'Кадр', render: (v) => (v.width && v.height ? `${v.width}×${v.height}, ${Math.round(v.fps ?? 0)} fps` : '—') },
    { key: 'uploaded', header: 'Загружено', render: (v) => fmtDateTime(v.uploaded_at) },
    { key: 'actions', header: '', render: (v) => (
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => setSelected(v)}>Параметры</Button>
          <Button variant="secondary" disabled={del.isPending} onClick={() => remove(v)}>Удалить</Button>
        </div>) },
  ]

  return (
    <>
      <PageHeader title="Видео для теста" />

      <Card title="Загрузка видео">
        <div className="flex flex-col gap-4">
          <SelectField label="Камера" value={camera} onChange={(e) => setCamera(e.target.value)} disabled={busy}
                       hint="Выберите камеру-«Видеофайл» с активной зоной и правилами СИЗ: события ML привязываются к ней.">
            <option value="">Без камеры</option>
            {(cams.data ?? []).map((c) => (
              <option key={c.id} value={c.id}>{c.name}{c.source_type === 'file' ? '' : ' (поток)'}</option>
            ))}
          </SelectField>
          {zoneIssue && (
            <p role="alert" className="rounded-lg bg-risk-mid-bg p-3 text-risk-mid-fg">
              У камеры нет активной зоны с обязательными СИЗ: события от ML будут отклонены. Настройте их в разделе «Управление камерами».
            </p>
          )}

          <label
            className={`flex min-h-32 cursor-pointer flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed p-5 text-center focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-ink ${dragOver ? 'border-ink bg-brand/20' : 'border-line bg-white'}`}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => { e.preventDefault(); setDragOver(false); const f = e.dataTransfer.files?.[0]; if (f && !busy) pick(f) }}
          >
            <input ref={inputRef} type="file" accept={ACCEPT} className="sr-only" disabled={busy}
                   onChange={(e) => pick(e.target.files?.[0] ?? null)} />
            <span className="break-all font-semibold">{file ? file.name : 'Перетащите видео сюда или нажмите, чтобы выбрать'}</span>
            <span className="text-[13px] text-muted">
              {file ? fmtSize(file.size) : 'mp4 (H.264), avi, mov, mkv, webm. mp4 воспроизводится в браузере и подходит для стоп-кадров.'}
            </span>
          </label>

          {check.error && <p role="alert" className="text-risk-high-fg">{check.error}</p>}
          {check.warning && <p className="text-risk-mid-fg">{check.warning}</p>}

          <div className="flex flex-wrap gap-2">
            <Button onClick={start} disabled={!file || !!check.error || busy}>{busy ? 'Загрузка…' : 'Загрузить'}</Button>
            {busy && <Button variant="secondary" onClick={() => abortRef.current?.abort()}>Отмена</Button>}
          </div>

          {progress && (
            <div role="status">
              <div className="h-2.5 rounded-full bg-line" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label="Загрузка видео">
                <div className="h-2.5 rounded-full border border-ink bg-brand" style={{ width: `${pct}%` }} />
              </div>
              <p className="mt-1 text-[13px] text-muted">
                {pct < 100
                  ? `Загружено ${fmtSize(progress.loaded)} из ${fmtSize(progress.total)} (${pct}%)`
                  : 'Файл передан, сервер читает метаданные видео…'}
              </p>
            </div>
          )}

          {message.text && (
            <p role={message.type === 'error' ? 'alert' : 'status'}
               className={`rounded-lg p-3 ${message.type === 'ok' ? 'bg-risk-ok-bg text-risk-ok-fg' : 'bg-risk-high-bg text-risk-high-fg'}`}>
              {message.text}
            </p>
          )}
        </div>
      </Card>

      <h2 className="text-lg font-semibold">Загруженные видео</h2>
      {videos.isPending && <p className="text-muted">Загрузка…</p>}
      {videos.isError && <p className="text-risk-high-fg">Не удалось загрузить список. Проверьте, что бэкенд запущен.</p>}
      {del.isError && <p className="text-risk-high-fg">Не удалось удалить видео.</p>}
      {videos.data && (videos.data.length
        ? <DataTable columns={columns} rows={videos.data} minWidth={900} />
        : <p className="text-muted">Видео ещё не загружались.</p>)}

      <Drawer open={!!selected} onClose={() => setSelected(null)} title={selected ? `Видео #${selected.id}` : 'Видео'}>
        {selected && <VideoDetails video={selected} camera={camerasById[selected.camera]} />}
      </Drawer>
    </>
  )
}
