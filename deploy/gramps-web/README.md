# Gramps Web — витрина для подтверждённого дерева

[Gramps Web](https://www.grampsweb.org/) — открытый веб-интерфейс для
просмотра и редактирования родословной: интерактивное дерево, веерная
диаграмма, хронология, карта мест, карточки источников и медиафайлы.

В связке с harness роли разделены:

- **SQLite-база `genealogy`** и журналы в `cases/` — рабочая лаборатория с
  гипотезами, OCR, локаторами и отрицательными результатами;
- **Gramps Web** — итоговое дерево для себя и родственников, куда переносятся
  подтверждённые (`documented` / `ground_truth`) ветви и явно помеченные
  реконструкции с привязкой к источникам.

## Запуск

```bash
cd deploy/gramps-web
docker compose up -d
```

По умолчанию сервис слушает только на `http://127.0.0.1:5055`. При первом
открытии Gramps Web предложит создать учётную запись владельца и загрузить
файл дерева (`.gramps` или `.ged`, например вымышленный демо-файл
[`examples/demo_orlov_tree.ged`](../../examples/demo_orlov_tree.ged)).

Для публикации семье вынесите сервис за обратный прокси (Caddy, Nginx,
Traefik, роутер с HTTPS) и задайте переменные окружения:

```bash
GRAMPSWEB_BASE_URL=https://tree.example.org/ \
GRAMPSWEB_FRONTEND_URL=https://tree.example.org/ \
docker compose up -d
```

Регистрация новых пользователей по умолчанию отключена
(`GRAMPSWEB_REGISTRATION_DISABLED=True`) — учётные записи для родственников
создаются из панели владельца.

## Резервное копирование и остановка

```bash
docker compose ps
docker compose logs -f
docker compose pull && docker compose up -d
docker compose down          # данные в Docker-томах сохраняются
```

Не добавляйте флаг `--volumes` к `docker compose down`, если не хотите удалить
базу, пользователей и загруженные медиафайлы. Перед крупными правками дерева
экспортируйте резервную копию в формате `.gramps` прямо из интерфейса Gramps Web.
