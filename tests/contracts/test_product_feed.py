"""Публичный XML Google Merchant Center, без учётной записи и ключа магазина."""

from io import BytesIO

import pytest
from PIL import Image

from qa.http import QaHttpClient
from qa.product_feed import read_feed, sample

pytestmark = pytest.mark.contract


def test_serbian_feed_is_public_and_locale_independent(config, steps):
    """Фид содержит уникальные сербские предложения независимо от языка браузера."""
    with steps("Получить XML гостем без cookie", "Все предложения соответствуют контракту RSS и Google"):
        offers = read_feed(config.web_url)
    with steps("Повторить запрос с английской локалью", "Состав, тексты, ссылки и цены не изменились"):
        english = read_feed(config.web_url, english=True)
        assert offers.keys() == english.keys()
        for variant, offer in offers.items():
            assert offer == english[variant], variant


def test_feed_primary_photos(config, steps):
    """Основные фото выборки открываются без перенаправлений и имеют размер от 500 × 500."""
    with QaHttpClient(config.web_url) as web:
        for offer in sample(read_feed(config.web_url)):
            with steps(f"Загрузить фото {offer.variant}", "Сервер отдал изображение минимум 500 × 500"):
                response = web.get(offer.image, publishable_key=False, allow_redirects=False)
                assert response.status_code == 200, (offer.variant, response.status_code)
                assert response.headers.get("Content-Type", "").startswith("image/")
                with Image.open(BytesIO(response.content)) as photo:
                    assert min(photo.size) >= 500, (offer.variant, photo.size)
                    photo.verify()
