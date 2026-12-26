-- Estoque total por referência, buscando por parte da referência ou da descrição (até 200 linhas).
-- Usada pela tela Estoque. O núcleo passa o termo já com os curingas (%termo%) e o \ como escape.
-- ? = termo da referência, ? = termo da descrição
SELECT pr.referencia                  AS REFERENCIA,
       MIN(pr.descricao)              AS DESCRICAO,
       MIN(pr.setor)                  AS SETOR,
       MIN(pr.unidade)                AS UNIDADE,
       COUNT(DISTINCT pr.id)          AS SKUS,
       COUNT(e.id)                    AS POSICOES,
       COALESCE(SUM(e.quantidade), 0) AS QTDE_TOTAL
FROM produtos pr
LEFT JOIN estoque e ON e.produto_id = pr.id
WHERE pr.referencia LIKE ? ESCAPE '\'
   OR pr.descricao  LIKE ? ESCAPE '\'
GROUP BY pr.referencia
ORDER BY pr.referencia
LIMIT 200
