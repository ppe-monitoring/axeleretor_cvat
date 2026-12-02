
import PageHeader from '../components/PageHeader'
import CameraTile from '../components/CameraTile'
import { useCameras, useViolations, useVideos } from '../api/hooks'
import { cameraToTile } from '../api/adapters'

export default function Cameras() {
  const cams = useCameras()
  const viol = useViolations()
  const videos = useVideos()

  if (cams.isPending) return <p className="text-muted">Загрузка камер…</p>
  if (cams.isError) return <p className="text-risk-high-fg">Не удалось загрузить камеры</p>

  const videoList = videos.data ?? []

  return (
    <>
      <PageHeader
        title="Камеры в реальном времени"
        filters={['Сетка 2×2', 'Все зоны']}
        actionLabel="Добавить камеру"
      />

      {viol.isError && (
        <p className="text-risk-mid-fg">
          Нарушения не загрузились — рамки на кадрах не показаны.
        </p>
      )}

      {videos.isError && (
        <p className="text-risk-mid-fg">
          Не удалось загрузить список видео.
        </p>
      )}

      <div className="grid grid-cols-[repeat(auto-fit,minmax(280px,1fr))] gap-4">
        {cams.data.map((c) => {
          const cameraVideos = videoList
            .filter(
              (v) =>
                Number(v.camera) === Number(c.id) &&
                v.file &&
                !v.file.startsWith('mock:')
            )
            .sort(
              (a, b) =>
                new Date(b.uploaded_at) - new Date(a.uploaded_at)
            )

          const latestVideo = cameraVideos[0]

          const videoUrl =
            latestVideo?.processed_video_url || latestVideo?.file

          const videoName = latestVideo?.processed_video_url
            ? `${latestVideo.original_name} — разметка ML`
            : latestVideo?.original_name

          return (
            <CameraTile
              key={c.id}
              {...cameraToTile(c, viol.data?.results ?? [])}
              videoUrl={videoUrl}
              videoName={videoName}
            />
          )
        })}
      </div>
    </>
  )
}
