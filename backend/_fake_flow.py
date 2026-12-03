"""Фейковый webhook-поток для ручной проверки UI. Отвечает фиксированным JSON."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

ANSWER = {
    "hypotheses": [
        {
            "label": "г. Западное, район ж/д вокзала",
            "lat": 55.612, "lon": 37.209, "radius_km": 2.5,
            "precision": "city", "confidence": 0.74, "group": "toponym",
            "reason": "Указатель «до г. Западное 12 км» и типовая панельная застройка на кадрах 85–130 с.",
            "next_check": "сверить силуэт вокзала с панорамами и поискать тот же указатель на кадрах",
        },
        {
            "label": "Р-105, 142 км",
            "lat": 55.701, "lon": 37.412, "radius_km": 2.5,
            "precision": "road", "confidence": 0.61, "group": "infra",
            "reason": "Километровый столб читается на двух кадрах; направление движения — на запад.",
            "next_check": "пройти участок Р-105 от 140 до 145 км и сверить повороты с одометрией",
        },
        {
            "label": "Смоленская область, южнее Дорогобужа",
            "confidence": 0.35, "group": "admin",
            "reason": "Смешанный лес и рельеф подходят, но топонимы указывают севернее.",
            "next_check": "отбросить, если укажут другие топонимы",
        },
    ],
    "place_queries": [{"text": "Западное", "kind": "place_mention"}],
    "region_query": None,
    "country": "RU",
    "road_posts": [{"road_ref": "Р-105", "km": 142}],
    "latitude_band": [55.2, 56.1],
    "landscape": ["forest", "road"],
    "summary": "Наиболее вероятно: подъезд к западнее крупного города по трассе Р-105, конец апреля, смешанный лес.",
    "search_queries": ["Р-105 142 км", "город Западное указатель 12 км"],
    "conflicts": ["Дата файла (март) противоречит фенологии на кадрах (почкование берёз, конец апреля)"],
    "confidence_note": "Координаты гипотез — предположение потока, справочником не сверены.",
}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = json.dumps(ANSWER, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", 8011), Handler).serve_forever()
