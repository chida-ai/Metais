# -*- coding: utf-8 -*-
"""Cria a planilha de entrada e a planilha de histórico vazias."""

import os
from datetime import datetime

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

PASTA = os.path.dirname(os.path.abspath(__file__))
ENTRADA = os.path.join(PASTA, "planilha_entrada.xlsx")
HISTORICO = os.path.join(PASTA, "historico_metais.xlsx")


def borda_fina():
    lado = Side(style="thin")
    return Border(left=lado, right=lado, top=lado, bottom=lado)


def criar_entrada():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Entrada"

    # Cabeçalho
    cabecalho = ["ID Amostra", "Matriz", "CA"]
    fill_header = PatternFill("solid", fgColor="1F4E79")
    font_header = Font(bold=True, color="FFFFFF", size=11)
    alinha_centro = Alignment(horizontal="center", vertical="center")

    for col, texto in enumerate(cabecalho, 1):
        cell = ws.cell(row=1, column=col, value=texto)
        cell.fill = fill_header
        cell.font = font_header
        cell.alignment = alinha_centro
        cell.border = borda_fina()

    # Linhas de exemplo (cinza claro)
    fill_exemplo = PatternFill("solid", fgColor="D9E1F2")
    exemplos = [
        (12345, "Água", "CA-2024-001"),
        (12346, "Solo", "CA-2024-002"),
        (12347, "Efluente", "CA-2024-003"),
    ]
    for r, (id_a, matriz, ca) in enumerate(exemplos, 2):
        for c, val in enumerate([id_a, matriz, ca], 1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.fill = fill_exemplo
            cell.border = borda_fina()
            cell.alignment = Alignment(horizontal="center")

    # Instruções na coluna E
    ws.cell(row=1, column=5, value="INSTRUÇÕES").font = Font(bold=True)
    instrucoes = [
        "1. Preencha ID Amostra com o número do myLIMS.",
        "2. Matriz: Água, Solo, Efluente, etc.",
        "3. CA: código do Controle Analítico (opcional).",
        "4. Salve este arquivo antes de carregar no app.",
        "5. As linhas de exemplo (linhas 2-4) podem ser apagadas.",
    ]
    for i, txt in enumerate(instrucoes, 2):
        ws.cell(row=i, column=5, value=txt).font = Font(italic=True, color="595959")

    # Larguras
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 4
    ws.column_dimensions["E"].width = 55

    ws.row_dimensions[1].height = 22

    # Proteção de cabeçalho (opcional, sem senha)
    wb.save(ENTRADA)
    print(f"Planilha de entrada criada: {ENTRADA}")


def criar_historico():
    if os.path.exists(HISTORICO):
        print(f"Histórico já existe: {HISTORICO}")
        return

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Histórico"

    cabecalho = [
        "Data Processamento",
        "ID Amostra",
        "Matriz",
        "CA",
        "Método",
        "Status",
        "Observação",
    ]
    fill_header = PatternFill("solid", fgColor="375623")
    font_header = Font(bold=True, color="FFFFFF", size=11)
    alinha_centro = Alignment(horizontal="center", vertical="center")

    for col, texto in enumerate(cabecalho, 1):
        cell = ws.cell(row=1, column=col, value=texto)
        cell.fill = fill_header
        cell.font = font_header
        cell.alignment = alinha_centro
        cell.border = borda_fina()

    larguras = [22, 16, 16, 18, 40, 14, 40]
    for col, larg in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(col)].width = larg

    ws.row_dimensions[1].height = 22
    wb.save(HISTORICO)
    print(f"Histórico criado: {HISTORICO}")


if __name__ == "__main__":
    criar_entrada()
    criar_historico()
    print("Planilhas prontas.")
