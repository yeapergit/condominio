"""Testes unitários puros (sem base de dados) das funções de dinheiro e datas."""
from datetime import date
from types import SimpleNamespace

import pytest

from condominio.finance import (fmt_euros, parse_euros, periodo_label, repartir_por_permilagem,
                                ultimos_periodos, vencimento_para)


class TestParseEuros:
    @pytest.mark.parametrize("texto,cents", [
        ("12", 1200), ("12,5", 1250), ("12,50", 1250), ("1.234,56", 123456), ("1234.56", 123456),
        ("0,01", 1), (" 7 € ", 700), ("1\u202f234,56\u00a0€", 123456), ("0,005", 1),
        ("1.500", 150000), ("1.234.567", 123456700), ("12.5", 1250), ("1.5", 150),
    ])
    def test_valores_validos(self, texto, cents):
        assert parse_euros(texto) == cents

    @pytest.mark.parametrize("texto", [None, "", "   ", "abc", "1,2,3", "NaN", "Infinity", "999999999999"])
    def test_valores_invalidos(self, texto):
        with pytest.raises(ValueError):
            parse_euros(texto)

    def test_zero_recusado_por_omissao(self):
        with pytest.raises(ValueError, match="positivo"):
            parse_euros("0,00")

    def test_zero_permitido(self):
        assert parse_euros("0,00", permitir_zero=True) == 0

    def test_negativo_recusado_por_omissao(self):
        with pytest.raises(ValueError, match="negativo"):
            parse_euros("-5")

    def test_negativo_permitido(self):
        assert parse_euros("-1.500,25", permitir_negativo=True) == -150025


class TestFmtEuros:
    @pytest.mark.parametrize("cents,texto", [
        (0, "0,00\u00a0€"), (None, "0,00\u00a0€"), (5, "0,05\u00a0€"), (123456, "1\u202f234,56\u00a0€"),
        (-50, "-0,50\u00a0€"), (100_000_000, "1\u202f000\u202f000,00\u00a0€"),
    ])
    def test_formato(self, cents, texto):
        assert fmt_euros(cents) == texto

    @pytest.mark.parametrize("cents", [1, 99, 123456, 987654321])
    def test_ida_e_volta(self, cents):
        assert parse_euros(fmt_euros(cents)) == cents


class TestDatas:
    def test_periodo_label(self):
        assert periodo_label("2026-01") == "jan 26"
        assert periodo_label("2027-12") == "dez 27"

    def test_ultimos_periodos_atravessa_o_ano(self):
        assert ultimos_periodos(3, date(2026, 2, 10)) == ["2025-12", "2026-01", "2026-02"]

    def test_ultimos_periodos_tamanho(self):
        p = ultimos_periodos(12, date(2026, 12, 1))
        assert len(p) == 12 and p[0] == "2026-01" and p[-1] == "2026-12"

    @pytest.mark.parametrize("periodo,dia,esperado", [
        ("2026-03", 8, date(2026, 3, 8)),
        ("2026-02", 31, date(2026, 2, 28)),
        ("2028-02", 31, date(2028, 2, 29)),
    ])
    def test_vencimento_limita_ao_fim_do_mes(self, periodo, dia, esperado):
        assert vencimento_para(periodo, dia) == esperado


class TestRepartir:
    @staticmethod
    def fr(*perms):
        return [SimpleNamespace(id=i + 1, permilagem=p) for i, p in enumerate(perms)]

    @pytest.mark.parametrize("total", [1, 2, 99, 100, 180_000, 300_001, 1_000_003])
    def test_soma_bate_ao_centimo(self, total):
        fracoes = self.fr(95, 95, 100, 100, 100, 100, 100, 100, 105, 105)
        assert sum(repartir_por_permilagem(total, fracoes).values()) == total

    def test_proporcional(self):
        partes = repartir_por_permilagem(1000, self.fr(250, 750))
        assert partes == {1: 250, 2: 750}

    def test_maior_resto_recebe_o_centimo(self):
        # 100 / 3 = 33,33 cada; sobra 1 cêntimo que vai para uma só fração
        partes = repartir_por_permilagem(100, self.fr(1, 1, 1))
        assert sorted(partes.values()) == [33, 33, 34]

    def test_permilagem_nao_soma_1000(self):
        partes = repartir_por_permilagem(600, self.fr(100, 200))
        assert partes == {1: 200, 2: 400}

    def test_sem_fracoes(self):
        assert repartir_por_permilagem(500, []) == {}
