from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException


def test_admin_comparison(monkeypatch):
    import main
    compare = Mock(wraps=main.secrets.compare_digest)
    monkeypatch.setattr(main.secrets, 'compare_digest', compare)
    monkeypatch.setenv('ADMIN_API_KEY', 'fixture')

    def request(token):
        return SimpleNamespace(headers={'Authorization': 'Bearer ' + token})

    main._require_admin(request('fixture'))
    compare.assert_called_once_with(b'fixture', b'fixture')
    for token in ('wrong', 'é', ''):
        with pytest.raises(HTTPException) as exc:
            main._require_admin(request(token))
        assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        main._require_admin(SimpleNamespace(headers={}))
    assert exc.value.status_code == 401
    monkeypatch.setenv('ADMIN_API_KEY', '\udcff')
    with pytest.raises(HTTPException) as exc:
        main._require_admin(request('fixture'))
    assert exc.value.status_code == 503
    monkeypatch.delenv('ADMIN_API_KEY')
    with pytest.raises(HTTPException) as exc:
        main._require_admin(request('fixture'))
    assert exc.value.status_code == 503
