"""Визуальная одометрия и масштаб.

Пакет оценивает движение камеры между двумя кадрами по ORB и
essential-матрице, накапливает относительную траекторию и подбирает
грубый масштаб. Метрика здесь приблизительная: точные расстояния
появятся только после интеграции в place_profile.
"""

from app.services.placeProfileService.odometry.odometry import extract_odometry
from app.services.placeProfileService.odometry.scale import estimate_scale
from app.services.placeProfileService.odometry.trajectory import TrajectoryAccumulator
from app.services.placeProfileService.odometry.visual_odometry import VisualOdometry


__all__ = [
    "TrajectoryAccumulator",
    "VisualOdometry",
    "estimate_scale",
    "extract_odometry",
]
