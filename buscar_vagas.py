import os
import re
import json
import time
import hashlib
import unicodedata
from datetime import datetime
import pandas as pd
from pydantic import BaseModel
from jobspy import scrape_jobs
from google import genai
from google.genai import types

ARQUIVO_PERFIL = "perfil.json"
ARQUIVO_VAGAS = "vagas.json"
ARQUIVO_VISTAS = "vagas_vistas.json"
MAX_VISTAS_DIA = 100
MAX_HISTORICO_VISTAS = 1000

class AvaliacaoVaga(BaseModel):
    nota: int
    stack_principal: list[str]
    modelo_trabalho: str
    resumo: str
    aplicar: bool

def carregar_json(caminho, padrao):
    if os.path.exists(caminho):
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    return padrao

def salvar_json(caminho, dados):
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

def gerar_id(link):
    return hashlib.md5(link.encode("utf-8")).hexdigest()[:10]

def normalizar_texto(texto):
    texto = str(texto).lower()
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(c)
    )

def titulo_bloqueado(titulo, perfil):
    t = normalizar_texto(titulo)
    bloqueio_fixo = [
        "estagio", "estagiario", "estagiaria", "intern", "internship",
        "aprendiz", "jovem aprendiz", "senior", "pleno", "coordenador", "gerente"
    ]
    bloqueio_perfil = [normalizar_texto(p) for p in perfil.get("palavras_bloqueadas_titulo", [])]
    for palavra in set(bloqueio_fixo + bloqueio_perfil):
        if re.search(rf"\b{re.escape(palavra)}\b", t):
            return True
    return False

def titulo_prioritario(titulo, perfil):
    t = normalizar_texto(titulo)
    prioritarias = [normalizar_texto(p) for p in perfil.get("palavras_prioritarias_titulo", [])]
    for palavra in set(["administrativo", "administrativa", "ti"] + prioritarias):
        if re.search(rf"\b{re.escape(palavra)}\b", t):
            return True
    return False

def avaliar_com_gemini(client, perfil, titulo, empresa, descricao):
    resumo_perfil = f"""
Formação: {perfil['formacao']}
Nível desejado: {perfil['nivel']}
Objetivo: {perfil.get('objetivo', '')}
Localização: {perfil['cidade']} (preferência: {', '.join(perfil['modelo_preferido'])})
Ferramentas/Skills: {', '.join(perfil['stack'])}
Experiências: {' | '.join(perfil.get('experiencias_destaque', []))}
Cursos: {', '.join(perfil.get('cursos', []))}
"""
    prompt = f"""
Avalie a compatibilidade da vaga abaixo com o perfil do candidato e dê uma nota de 0 a 10 seguindo estes critérios:
- Área e atividades (peso 4): aderência a rotinas administrativas, financeiras, operações, marketing ou suporte de TI.
- Ferramentas e skills (peso 2): uso de Excel, TOTVS, ZEEV, 1DOC, sistemas de gestão, Canva ou atendimento.
- Nível do cargo (peso 2): compatível com Assistente, Auxiliar, Trainee ou Júnior/Analista Júnior.
- Localização e modelo (peso 2): Remoto ou Híbrido/Presencial em Recife ou Região Metropolitana.

REGRAS RÍGIDAS DE DESCARTE (dê nota <= 2 e aplicar=false):
- Vaga de Estágio, Estagiário ou Jovem Aprendiz.
- Vaga presencial em outra cidade/estado fora da Região Metropolitana do Recife.
- Vaga de nível Sênior ou liderança.

Defina aplicar=true apenas se a nota for >= 6.
No campo modelo_trabalho, retorne apenas: Remoto, Híbrido, Presencial ou Não informado.

PERFIL:
{resumo_perfil}

VAGA:
Título: {titulo}
Empresa: {empresa}
Descrição: {str(descricao)[:4000]}
"""
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=AvaliacaoVaga,
            temperature=0.1,
        ),
    )
    return json.loads(resp.text)

def main():
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    perfil = carregar_json(ARQUIVO_PERFIL, {})
    vagas = carregar_json(ARQUIVO_VAGAS, [])
    vistas = carregar_json(ARQUIVO_VISTAS, [])
    hoje = datetime.now().strftime("%Y-%m-%d")
    vistas_hoje = 0
    novas_adicionadas = 0

    for termo in perfil.get("termos_busca", []):
        if vistas_hoje >= MAX_VISTAS_DIA:
            break

        try:
            df = scrape_jobs(
                site_name=["indeed", "linkedin", "glassdoor"],
                search_term=termo,
                location="Recife, Pernambuco, Brazil",
                results_wanted=10,
                hours_old=168,
                country_indeed="Brazil",
            )
            print(f"Termo '{termo}': {0 if df is None else len(df)} vagas encontradas.")
        except Exception as e:
            print(f"Erro ao buscar '{termo}': {e}")
            continue

        if df is None or df.empty:
            continue

        for _, row in df.iterrows():
            if vistas_hoje >= MAX_VISTAS_DIA:
                break

            link = str(row.get("job_url", "")).strip()
            if not link or link in vistas:
                continue

            vistas.append(link)
            vistas_hoje += 1

            titulo = str(row.get("title", ""))
            if titulo_bloqueado(titulo, perfil):
                continue

            eh_prioritaria = titulo_prioritario(titulo, perfil)
            descricao = row.get("description", "")
            tem_descricao = bool(descricao) and not pd.isna(descricao)

            avaliacao = None
            if tem_descricao:
                time.sleep(4.5)
                try:
                    avaliacao = avaliar_com_gemini(
                        client,
                        perfil,
                        titulo,
                        str(row.get("company", "")),
                        descricao,
                    )
                except Exception as e:
                    print(f"Erro na API do Gemini para '{titulo}': {e}")

            if avaliacao and (avaliacao["aplicar"] or eh_prioritaria):
                vagas.append({
                    "id": gerar_id(link),
                    "titulo": titulo,
                    "empresa": str(row.get("company", "")),
                    "plataforma": str(row.get("site", "")).capitalize(),
                    "nota_ia": avaliacao["nota"],
                    "prioritaria": eh_prioritaria,
                    "modelo_trabalho": avaliacao["modelo_trabalho"],
                    "stack": avaliacao["stack_principal"],
                    "resumo_ia": avaliacao["resumo"],
                    "link": link,
                    "data_coleta": hoje,
                    "status": "nova",
                    "respostas_geradas": {}
                })
                novas_adicionadas += 1
            elif eh_prioritaria:
                vagas.append({
                    "id": gerar_id(link),
                    "titulo": titulo,
                    "empresa": str(row.get("company", "")),
                    "plataforma": str(row.get("site", "")).capitalize(),
                    "nota_ia": 0,
                    "prioritaria": True,
                    "modelo_trabalho": "Não informado",
                    "stack": [],
                    "resumo_ia": "Vaga prioritária (Adm/TI) salva sem avaliação da IA.",
                    "link": link,
                    "data_coleta": hoje,
                    "status": "nova",
                    "respostas_geradas": {}
                })
                novas_adicionadas += 1

        time.sleep(5)

    salvar_json(ARQUIVO_VISTAS, vistas[-MAX_HISTORICO_VISTAS:])
    salvar_json(ARQUIVO_VAGAS, vagas)
    print(f"Concluído. {vistas_hoje}/{MAX_VISTAS_DIA} vagas vistas hoje. {novas_adicionadas} novas aprovadas (total em {ARQUIVO_VAGAS}: {len(vagas)}).")

if __name__ == "__main__":
    main()
