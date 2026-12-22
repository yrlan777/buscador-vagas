import os
import json
import hashlib
from datetime import datetime
import pandas as pd
from pydantic import BaseModel
from jobspy import scrape_jobs
from google import genai
from google.genai import types

ARQUIVO_PERFIL = "perfil.json"
ARQUIVO_VAGAS = "vagas.json"
ARQUIVO_VISTAS = "vagas_vistas.json"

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
Avalie a compatibilidade da vaga abaixo com o perfil do candidato e dê uma nota de 0 a 10.
Defina aplicar=true apenas se a nota for >= 7.
No campo modelo_trabalho, retorne apenas: Remoto, Híbrido, Presencial ou Não informado.

PERFIL:
{resumo_perfil}

VAGA:
Título: {titulo}
Empresa: {empresa}
Descrição: {str(descricao)[:4000]}
"""
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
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
    vistas = set(carregar_json(ARQUIVO_VISTAS, []))
    hoje = datetime.now().strftime("%Y-%m-%d")
    novas_adicionadas = 0

    for termo in perfil.get("termos_busca", []):
        try:
            df = scrape_jobs(
                site_name=["indeed", "linkedin", "glassdoor"],
                search_term=termo,
                location="Recife, Pernambuco, Brazil",
                results_wanted=15,
                hours_old=24,
                country_indeed="Brazil",
            )
        except Exception as e:
            print(f"Erro ao buscar '{termo}': {e}")
            continue

        if df is None or df.empty:
            continue

        for _, row in df.iterrows():
            link = str(row.get("job_url", "")).strip()
            if not link or link in vistas:
                continue

            vistas.add(link)
            descricao = row.get("description", "")
            if not descricao or pd.isna(descricao):
                continue

            try:
                avaliacao = avaliar_com_gemini(
                    client,
                    perfil,
                    str(row.get("title", "")),
                    str(row.get("company", "")),
                    descricao,
                )
            except Exception as e:
                print(f"Erro na API do Gemini para '{row.get('title', '')}': {e}")
                continue

            if avaliacao["aplicar"]:
                vagas.append({
                    "id": gerar_id(link),
                    "titulo": str(row.get("title", "")),
                    "empresa": str(row.get("company", "")),
                    "plataforma": str(row.get("site", "")).capitalize(),
                    "nota_ia": avaliacao["nota"],
                    "modelo_trabalho": avaliacao["modelo_trabalho"],
                    "stack": avaliacao["stack_principal"],
                    "resumo_ia": avaliacao["resumo"],
                    "link": link,
                    "data_coleta": hoje,
                    "status": "nova",
                    "respostas_geradas": {}
                })
                novas_adicionadas += 1

    salvar_json(ARQUIVO_VISTAS, list(vistas))
    salvar_json(ARQUIVO_VAGAS, vagas)
    print(f"Concluído. {novas_adicionadas} novas vagas aprovadas salvas em {ARQUIVO_VAGAS}.")

if __name__ == "__main__":
    main()
