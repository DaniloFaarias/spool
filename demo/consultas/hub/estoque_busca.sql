-- Estoque total por referência, buscando por parte da referência ou da descrição (até 200 linhas).
-- Usada pela tela Estoque. O núcleo passa o termo já com os curingas (%termo%) e o \ como escape.
-- UPPER dos dois lados: PostgreSQL, Oracle e Firebird diferenciam maiúsculas no LIKE.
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
WHERE UPPER(pr.referencia) LIKE UPPER(CAST(? AS VARCHAR(100))) ESCAPE '\'
   OR UPPER(pr.descricao)  LIKE UPPER(CAST(? AS VARCHAR(100))) ESCAPE '\'
GROUP BY pr.referencia
ORDER BY pr.referencia
LIMIT 200
