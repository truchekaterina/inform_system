import pytest


def test_demo_embedding():
    """Демонстрационный кодировщик детерминирован, нормирован и не требует моделей."""
    import math

    from src.filter.adapters import demo, embedding
    from src.filter.adapters.demo import DemoEmbedding

    model = DemoEmbedding()
    first = model.query("Какой срок оформления пропуска?")
    assert first == model.query("Какой срок оформления пропуска?")
    assert len(first) == demo.DIMENSIONS == 384
    assert math.isclose(sum(x * x for x in first), 1.0, abs_tol=1e-9)
    assert embedding.validate(first) == first
    # Пустой и служебный запросы ортогональны векторам документов.
    empty = model.query("и в на")
    assert empty[demo.DIMENSIONS - 1] == 1.0
    assert sum(a * b for a, b in zip(first, empty, strict=True)) == 0.0
    # Совпадение слов даёт сходство выше порога демонстрационной поставки.
    text = "Срок оформления пропуска — 3 дня после подачи заявления в кадровый отдел."
    score = sum(a * b for a, b in zip(first, model.passages([text])[0], strict=True))
    assert score >= demo.THRESHOLD
    assert embedding.local_model() is embedding.local_model()
    assert embedding.identity() == (demo.MODEL, demo.REVISION)
    assert embedding.threshold() == demo.THRESHOLD
    with pytest.raises(ValueError, match="лимит"):
        model.query("пропуск " * 600)
    with pytest.raises(ValueError, match="лимит"):
        model.passages(["текст " * 600])


@pytest.mark.parametrize("damage", ["missing", "broken", "changed"])
def test_permissions_fail_closed(tmp_path, damage):
    from src.filter.domain import external_transfer as transfer

    path = tmp_path / "permissions.json"
    assert len(transfer.DEMO_CORPUS) == 40
    if damage == "broken":
        path.write_text("{", encoding="utf-8")
    if damage == "changed":
        text = transfer.TRANSFER_FILE.read_text(encoding="utf-8")
        path.write_text(text.replace("access-rules", "another"), encoding="utf-8")
    assert transfer._load_permissions(path) == ({}, "")
