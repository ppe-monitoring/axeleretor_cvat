
import { useState } from 'react'
import Button from './Button'
import { useSaveZone, useVideos } from '../api/hooks'
import { parseApiError } from '../api/client'

export default function ZoneEditor({ zone, camera }) {
  const videos = useVideos()
  const save = useSaveZone()

  const [videoId, setVideoId] = useState('')
  const [points, setPoints] = useState(zone.polygon ?? [])
  const [frozen, setFrozen] = useState(false)

  const availableVideos = (videos.data ?? []).filter(
    (v) => v.camera === camera.id && v.file && !v.file.startsWith('mock:')
  )

  const selectedVideo =
    availableVideos.find((v) => String(v.id) === videoId) ??
    availableVideos[0]

  function addPoint(e) {
    if (!frozen) return

    const rect = e.currentTarget.getBoundingClientRect()
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height))

    setPoints((prev) => [...prev, [x, y]])
  }

  function undoPoint() {
    setPoints((prev) => prev.slice(0, -1))
  }

  function clearPoints() {
    setPoints([])
  }

  function savePolygon() {
    save.mutate(
      {
        id: zone.id,
        data: { polygon: points.length >= 3 ? points : null },
      },
    )
  }

  const polygonString = points.map(([x, y]) => `${x},${y}`).join(' ')

  if (videos.isPending) {
    return <p className="text-sm text-muted">Загрузка видео…</p>
  }

  if (videos.isError) {
    return <p className="text-sm text-risk-high-fg">Не удалось загрузить видео.</p>
  }

  return (
    <div className="mt-3 flex flex-col gap-3 border-t border-line pt-3">
      <div>
        <h3 className="font-semibold">Границы зоны</h3>
        <p className="text-sm text-muted">
          Выберите видео этой камеры, остановите его на нужном кадре
          и отметьте вершины зоны.
        </p>
      </div>

      {!availableVideos.length ? (
        <p className="rounded-lg bg-risk-mid-bg p-3 text-sm text-risk-mid-fg">
          Для этой камеры пока нет доступных видео. Сначала загрузите
          видео в разделе «Видео для теста».
        </p>
      ) : (
        <>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Видео</span>
            <select
              className="min-h-11 rounded-lg border border-line bg-white px-3"
              value={selectedVideo ? String(selectedVideo.id) : ''}
              onChange={(e) => {
                setVideoId(e.target.value)
                setFrozen(false)
              }}
            >
              {availableVideos.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.original_name}
                </option>
              ))}
            </select>
          </label>

          {selectedVideo && (
            <>
              <div className="relative overflow-hidden rounded-lg bg-ink-800">
                <video
                  key={selectedVideo.id}
                  src={selectedVideo.file}
                  controls
                  preload="metadata"
                  className="block h-auto w-full"
                  onPlay={() => setFrozen(false)}
                />

                {frozen && (
                  <svg
                    viewBox="0 0 1 1"
                    preserveAspectRatio="none"
                    className="absolute inset-0 h-full w-full cursor-crosshair"
                    onClick={addPoint}
                  >
                    {points.length >= 3 && (
                      <polygon
                        points={polygonString}
                        fill="rgba(30, 142, 90, 0.2)"
                        stroke="#1E8E5A"
                        strokeWidth="0.003"
                        vectorEffect="non-scaling-stroke"
                      />
                    )}

                    {points.length > 0 && (
                      <polyline
                        points={polygonString}
                        fill="none"
                        stroke="#FACC15"
                        strokeWidth="0.003"
                        vectorEffect="non-scaling-stroke"
                      />
                    )}

                    {points.map(([x, y], i) => (
                      <circle
                        key={i}
                        cx={x}
                        cy={y}
                        r="0.008"
                        fill="#FACC15"
                        stroke="#111827"
                        strokeWidth="0.002"
                      />
                    ))}
                  </svg>
                )}
              </div>

              <p className="text-sm text-muted">
                {frozen
                  ? 'Кадр зафиксирован. Нажимайте на изображение, чтобы добавлять точки.'
                  : 'Воспроизведите видео и остановите его на подходящем кадре.'}
              </p>

              <div className="flex flex-wrap gap-2">
                <Button
                  variant="secondary"
                  onClick={() => {
                    const video = document.querySelector(
                      `video[src="${CSS.escape(selectedVideo.file)}"]`
                    )
                    if (video) {
                      video.pause()
                      setFrozen(true)
                    }
                  }}
                >
                  Зафиксировать кадр
                </Button>

                <Button
                  variant="secondary"
                  disabled={!points.length}
                  onClick={undoPoint}
                >
                  Отменить точку
                </Button>

                <Button
                  variant="secondary"
                  disabled={!points.length}
                  onClick={clearPoints}
                >
                  Очистить
                </Button>
              </div>

              <p className="text-sm text-muted">
                Отмечено точек: {points.length}. Для сохранения области
                нужно минимум 3 точки.
              </p>

              <Button
                disabled={points.length > 0 && points.length < 3 || save.isPending}
                onClick={savePolygon}
              >
                {save.isPending ? 'Сохранение…' : 'Сохранить границы'}
              </Button>

              {save.isError && (
                <p role="alert" className="text-sm text-risk-high-fg">
                  {parseApiError(save.error).message}
                </p>
              )}

              {save.isSuccess && (
                <p className="text-sm text-risk-ok-fg">
                  Границы зоны сохранены.
                </p>
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
