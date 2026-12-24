#!/usr/bin/env python
"""直接向数据库写入一个超级管理员账号。

默认只打印 SQL，不修改数据库；加 --execute 才会执行 INSERT。

用法：
    python scripts/create_superuser_sql.py --phone 13800138000
    python scripts/create_superuser_sql.py --phone 13800138000 --password Admin123456 --execute

Docker：
    docker compose exec backend python scripts/create_superuser_sql.py \
        --phone 13800138000 --password Admin123456 --execute
"""

import argparse
import os
import secrets
import string
import sys

import django


def generate_password(length=16):
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(c.islower() for c in password)
            and any(c.isupper() for c in password)
            and any(c.isdigit() for c in password)
        ):
            return password


def sql_literal(value):
    if value is None:
        return "NULL"
    value = str(value).replace("\\", "\\\\").replace("'", "''")
    return f"'{value}'"


def build_sql(phone, password_hash, nickname, email):
    return f"""INSERT INTO `blog_user` (
  `password`, `last_login`, `is_superuser`, `username`, `first_name`, `last_name`, `email`,
  `is_staff`, `is_active`, `date_joined`, `phone`, `nickname`, `avatar`, `intro`, `gender`,
  `created_at`, `updated_at`, `email_verified`, `is_deleted`,
  `email_verification_token`, `email_verification_sent_at`
) VALUES (
  {sql_literal(password_hash)}, NULL, 1, {sql_literal(phone)}, '', '', {sql_literal(email)},
  1, 1, NOW(), {sql_literal(phone)}, {sql_literal(nickname)},
  'https://picsum.photos/200/200', '', 2,
  NOW(), NOW(), 1, 0, NULL, NULL
)
ON DUPLICATE KEY UPDATE
  `password` = VALUES(`password`),
  `is_superuser` = 1,
  `is_staff` = 1,
  `is_active` = 1,
  `is_deleted` = 0,
  `nickname` = VALUES(`nickname`),
  `email` = VALUES(`email`),
  `updated_at` = NOW();"""


def main():
    parser = argparse.ArgumentParser(description="直接向数据库写入超级管理员")
    parser.add_argument("--phone", required=True, help="11 位手机号，作为登录账号")
    parser.add_argument("--password", default=None, help="登录密码；不传则自动生成")
    parser.add_argument("--nickname", default="超级管理员", help="昵称")
    parser.add_argument("--email", default="admin@example.com", help="邮箱")
    parser.add_argument("--execute", action="store_true", help="真正执行 SQL；默认只打印")
    args = parser.parse_args()

    if not (len(args.phone) == 11 and args.phone.isdigit()):
        print("手机号格式不正确，请输入 11 位数字")
        sys.exit(1)

    password = args.password or generate_password()
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, base_dir)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "blog_project.settings")
    django.setup()

    from django.contrib.auth.hashers import make_password
    from django.db import connection

    password_hash = make_password(password)
    sql = build_sql(args.phone, password_hash, args.nickname, args.email)

    print("=" * 60)
    print("管理员账号")
    print("=" * 60)
    print(f"手机号: {args.phone}")
    print(f"昵称:   {args.nickname}")
    print(f"密码:   {password}")
    print()
    print("SQL:")
    print(sql)

    if not args.execute:
        print("\n当前只是预览，没有写入数据库。")
        print("确认无误后加 --execute 再执行一次。")
        return

    with connection.cursor() as cursor:
        cursor.execute(sql)
        cursor.execute(
            "SELECT id, phone, nickname, is_staff, is_superuser, is_active "
            "FROM blog_user WHERE phone = %s",
            [args.phone],
        )
        row = cursor.fetchone()

    print("\n已写入数据库：")
    print(f"  id={row[0]} phone={row[1]} nickname={row[2]} "
          f"is_staff={row[3]} is_superuser={row[4]} is_active={row[5]}")
    print("请使用上面的手机号和密码登录后台。")


if __name__ == "__main__":
    main()
