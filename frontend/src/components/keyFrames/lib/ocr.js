import { roundTime } from "./format.js";

function stageObservations(job) {
  const stage = job?.stages?.visual_analysis;

  if (!stage) {
    return job?.stages?.ocr?.observations || [];
  }

  const aggregated = stage?.result?.text_observations;

  if (Array.isArray(aggregated) && aggregated.length) {
    return aggregated;
  }

  return (stage.observations || []).filter(
    (item) => item?.data?.kind === "text_observation"
      || item?.extractor === "rapidocr",
  );
}

export function ocrObservations(job) {
  return stageObservations(job).filter(
    (item) => Boolean(item?.text) && item.review !== "rejected",
  );
}

export function textsForFrame(observations, frame) {
  const texts = observations
    .filter((item) => (
      (frame.artifact && item.frame_artifact === frame.artifact)
      || roundTime(Number(item.start)) === roundTime(frame.timestamp)
    ))
    .map((item) => item.corrected_text ?? item.text)
    .filter(Boolean);

  return [...new Set(texts)];
}
