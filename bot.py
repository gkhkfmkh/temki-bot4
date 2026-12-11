import asyncio
import html
import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode, ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ChatJoinRequest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
TOKEN = os.getenv('BOT_TOKEN', '')
OWNER = int(os.getenv('OWNER_ID', '5665519318'))
DATA = Path(os.getenv('DATA_DIR', str(ROOT)))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'playfunpay.sqlite3'
router = Router()
log = logging.getLogger('playfunpay')

def now(): return datetime.now(timezone.utc).isoformat()
def esc(value): return html.escape(str(value))

@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    try:
        with c: yield c
    finally: c.close()

def init():
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, name TEXT, joined TEXT, seen TEXT, blocked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS tariffs(code TEXT PRIMARY KEY,title TEXT NOT NULL,price INTEGER NOT NULL,description TEXT NOT NULL,channel TEXT DEFAULT '',visible INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS managers(username TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS access(user_id INTEGER,code TEXT,created TEXT,PRIMARY KEY(user_id,code),FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(code) REFERENCES tariffs(code));
        CREATE TABLE IF NOT EXISTS invites(link TEXT PRIMARY KEY,user_id INTEGER,code TEXT,chat_id INTEGER,expires INTEGER);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,actor INTEGER,action TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS views(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER,code TEXT,created TEXT);
        ''')
        c.executemany('INSERT OR IGNORE INTO settings VALUES (?,?)', [('channel','@playfunpay'),('chat','https://t.me/playfunpayc'),('ads','https://t.me/playfunpay1'),('welcome','Закрытые материалы и сообщество PlayFunpay.'),('faq','BASIC и PLUS — независимые каналы. Доступ бессрочный. По вопросам доступа обращайтесь к администрации.'),('maintenance','0'),('banner','')])
        c.executemany('INSERT OR IGNORE INTO tariffs(code,title,price,description) VALUES (?,?,?,?)',[('basic','BASIC',129,'Описание скоро появится.'),('plus','PLUS',199,'Описание скоро появится.')])
        if not c.execute("SELECT 1 FROM settings WHERE key='seeded'").fetchone():
            c.execute('INSERT OR IGNORE INTO managers VALUES (?)',('@dddd_fake',)); c.execute("INSERT INTO settings VALUES ('seeded','1')")

def rows(sql,*args):
    with db() as c: return c.execute(sql,args).fetchall()
def one(sql,*args):
    r=rows(sql,*args); return r[0] if r else None
def write(sql,*args):
    with db() as c: c.execute(sql,args)
def setting(key):
    r=one('SELECT value FROM settings WHERE key=?',key); return r['value'] if r else ''
def audit(action): write('INSERT INTO events(actor,action,created) VALUES (?,?,?)',OWNER,action,now())
def register(u):
    write('INSERT INTO users(id,username,name,joined,seen) VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET username=excluded.username,name=excluded.name,seen=excluded.seen',u.id,u.username,u.full_name,now(),now())
def btn(text,data=None,url=None): return InlineKeyboardButton(text=text,callback_data=data,url=url)
def kb(*lines): return InlineKeyboardMarkup(inline_keyboard=[list(x) for x in lines])
def back(target='home'): return [btn('‹ Назад',target)]
def header(section): return f'<b>PLAYFUNPAY / {esc(section)}</b>\n<code>━━━━━━━━━━━━━━━━━━━━</code>\n\n'
def channel_url(): return 'https://t.me/'+setting('channel').lstrip('@')

async def screen(event,text,keyboard=None):
    if isinstance(event,CallbackQuery):
        try: await event.answer()
        except TelegramBadRequest: pass
        try:
            if event.message.photo:
                await event.message.edit_caption(caption=text,reply_markup=keyboard)
            else: await event.message.edit_text(text,reply_markup=keyboard,disable_web_page_preview=True)
            return
        except TelegramBadRequest as e:
            if 'message is not modified' in str(e): return
        await event.message.answer(text,reply_markup=keyboard,disable_web_page_preview=True)
    else: await event.answer(text,reply_markup=keyboard,disable_web_page_preview=True)

async def gate(event,bot):
    u=event.from_user; register(u)
    if u.id==OWNER: return True
    if one('SELECT blocked FROM users WHERE id=?',u.id)['blocked']:
        await screen(event,header('ACCESS')+'Доступ ограничен.'); return False
    if setting('maintenance')=='1':
        await screen(event,header('SERVICE')+'Ведутся технические работы.'); return False
    try:
        member=await bot.get_chat_member(setting('channel'),u.id)
        if member.status in (ChatMemberStatus.MEMBER,ChatMemberStatus.ADMINISTRATOR,ChatMemberStatus.CREATOR) or (member.status==ChatMemberStatus.RESTRICTED and member.is_member): return True
    except Exception:
        log.exception('Membership check failed')
        await screen(event,header('SERVICE')+'Не удалось проверить подписку. Попробуйте позже.',kb([btn('Повторить','home')])); return False
    await screen(event,header('ACCESS')+'Для входа подпишитесь на официальный канал.',kb([btn('Открыть канал',url=channel_url())],[btn('Проверить подписку','home')]))
    return False

async def home(event,bot):
    if not await gate(event,bot): return
    keyboard=kb([btn('◆ PRIVATE ACCESS','catalog')],[btn('Мой профиль','profile'),btn('Информация','info')],[btn('Канал',url=channel_url()),btn('Чат',url=setting('chat'))],[btn('Реклама',url=setting('ads')),btn('Поддержка','support')])
    text=header('HUB')+'<i>OFFICIAL COMMUNITY</i>\n\n'+esc(setting('welcome'))+'\n\n<b>● Доступ открыт</b>'
    if isinstance(event,Message) and setting('banner'):
        try: await event.answer_photo(setting('banner'),caption=text,reply_markup=keyboard); return
        except TelegramBadRequest: log.warning('Invalid banner')
    await screen(event,text,keyboard)

@router.message(CommandStart())
async def start(m:Message,bot:Bot,state:FSMContext):
    await state.clear(); await home(m,bot)

@router.callback_query(F.data.in_({'home','catalog','profile','info','support'}) | F.data.startswith('tariff:') | F.data.startswith('join:'))
async def public(q:CallbackQuery,bot:Bot):
    if not await gate(q,bot): return
    data=q.data; uid=q.from_user.id
    if data=='home': await home(q,bot); return
    if data=='catalog':
        items=rows('SELECT * FROM tariffs WHERE visible=1 ORDER BY price')
        await screen(q,header('PRIVATE')+'Два независимых закрытых пространства. Бессрочный доступ.',kb(*[[btn(f"{t['title']} · {t['price']} ₽",'tariff:'+t['code'])] for t in items],back())); return
    if data.startswith('tariff:'):
        code=data.split(':',1)[1]; t=one('SELECT * FROM tariffs WHERE code=? AND visible=1',code)
        if not t: await screen(q,'Раздел недоступен.',kb(back('catalog'))); return
        write('INSERT INTO views(user_id,code,created) VALUES (?,?,?)',uid,code,now())
        await screen(q,header(t['title'])+f"<b>{t['price']} ₽</b> · бессрочно\n\n{esc(t['description'])}",kb([btn('Контакты администрации','support')],back('catalog'))); return
    if data=='profile':
        owned=rows('SELECT t.* FROM access a JOIN tariffs t ON t.code=a.code WHERE a.user_id=?',uid)
        await screen(q,header('PROFILE')+f'ID: <code>{uid}</code>\n\nДоступы: '+(', '.join(esc(t['title']) for t in owned) or 'нет'),kb(*[[btn('Войти · '+t['title'],'join:'+t['code'])] for t in owned],back())); return
    if data=='info': await screen(q,header('INFO')+esc(setting('faq')),kb(back())); return
    if data=='support':
        await screen(q,header('CONTACT')+'Контакты администрации проекта.',kb(*[[btn(r['username'],url='https://t.me/'+r['username'].lstrip('@'))] for r in rows('SELECT * FROM managers ORDER BY username')],back())); return
    code=data.split(':',1)[1]
    t=one('SELECT t.* FROM tariffs t JOIN access a ON a.code=t.code WHERE a.user_id=? AND t.code=?',uid,code)
    if not t or not t['channel']: await screen(q,'Доступ или канал не настроен. Обратитесь в поддержку.',kb(back('profile'))); return
    try:
        chat=await bot.get_chat(int(t['channel']))
        import time
        expires=int(time.time())+600
        invite=await bot.create_chat_invite_link(chat.id,expire_date=expires,creates_join_request=True,name=f'PF {uid}')
        write('INSERT INTO invites VALUES (?,?,?,?,?)',invite.invite_link,uid,code,chat.id,expires)
        await screen(q,header('INVITE')+'Ссылка действует 10 минут. Заявка проверяется по вашему ID.',kb([btn('Вступить',url=invite.invite_link)],back('profile')))
    except Exception:
        log.exception('Invite failed'); await screen(q,'Не удалось создать приглашение. Обратитесь в поддержку.',kb(back('profile')))

@router.chat_join_request()
async def join_request(req:ChatJoinRequest,bot:Bot):
    if not req.invite_link: return
    r=one('SELECT * FROM invites WHERE link=?',req.invite_link.invite_link)
    if not r: return
    import time
    allowed=r['user_id']==req.from_user.id and r['chat_id']==req.chat.id and r['expires']>=time.time() and one('SELECT 1 FROM access WHERE user_id=? AND code=?',r['user_id'],r['code'])
    try:
        if allowed:
            await bot.approve_chat_join_request(req.chat.id,req.from_user.id)
            await bot.revoke_chat_invite_link(req.chat.id,r['link']); write('DELETE FROM invites WHERE link=?',r['link'])
        else: await bot.decline_chat_join_request(req.chat.id,req.from_user.id)
    except Exception: log.exception('Join request failed')

class Edit(StatesGroup):
    value=State()

async def admin_panel(e):
    await screen(e,header('CONTROL')+'<b>Панель владельца</b>',kb([btn('Тарифы','a:tariffs'),btn('Менеджеры','a:managers')],[btn('Доступы','a:access'),btn('Статистика','a:stats')],[btn('Настройки','a:settings'),btn('Рассылка','a:broadcast')],[btn('Журнал','a:logs'),btn('Пользователи','a:users')],[btn('Выйти','home')]))

@router.message(Command('admin'))
async def admin(m:Message,state:FSMContext):
    if m.from_user.id!=OWNER: return
    await state.clear(); await admin_panel(m)

async def prompt(q,state,kind,text):
    await state.set_state(Edit.value); await state.update_data(kind=kind)
    await screen(q,header('EDITOR')+text+'\n\n/cancel — отмена',kb(back('a:root')))

@router.callback_query(F.data.startswith('a:'))
async def admin_callback(q:CallbackQuery,state:FSMContext):
    if q.from_user.id!=OWNER: await q.answer('Нет доступа',show_alert=True); return
    await state.clear(); p=q.data.split(':'); action=p[1]
    if action=='root': await admin_panel(q)
    elif action=='tariffs':
        await screen(q,header('TARIFFS'),kb(*[[btn(t['title'],'a:tariff:'+t['code'])] for t in rows('SELECT * FROM tariffs')],back('a:root')))
    elif action=='tariff':
        t=one('SELECT * FROM tariffs WHERE code=?',p[2]); code=t['code']
        await screen(q,header(t['title'])+f"Цена: {t['price']} ₽\nКанал: {esc(t['channel'] or 'не задан')}\n\n{esc(t['description'])}",kb([btn('Цена',f'a:edit:{code}:price'),btn('Название',f'a:edit:{code}:title')],[btn('Описание',f'a:edit:{code}:description'),btn('ID канала',f'a:edit:{code}:channel')],[btn('Скрыть / показать',f'a:toggle:{code}')],back('a:tariffs')))
    elif action=='toggle':
        write('UPDATE tariffs SET visible=1-visible WHERE code=?',p[2]); audit('toggle '+p[2]); await admin_panel(q)
    elif action=='edit': await prompt(q,state,':'.join(p[1:]),'Введите новое значение. Для канала используйте числовой ID вида -100…')
    elif action=='managers':
        await screen(q,header('MANAGERS')+'\n'.join(esc(r['username']) for r in rows('SELECT * FROM managers')),kb([btn('Добавить','a:manager_add'),btn('Удалить','a:manager_del')],back('a:root')))
    elif action in ('manager_add','manager_del'): await prompt(q,state,action,'Введите @username менеджера.')
    elif action=='settings':
        await screen(q,header('SETTINGS'),kb(*[[btn(label,'a:setting:'+key)] for key,label in [('channel','Основной канал'),('chat','Общий чат'),('ads','Реклама'),('welcome','Приветствие'),('faq','Информация'),('banner','Баннер (фото)'),('maintenance','Техработы (0/1)')]],back('a:root')))
    elif action=='setting': await prompt(q,state,'setting:'+p[2],'Введите значение или отправьте фото для баннера. Для удаления баннера отправьте 0.')
    elif action=='access': await screen(q,header('ACCESS')+'Ручное управление правами.',kb([btn('Выдать','a:grant'),btn('Отозвать','a:revoke')],back('a:root')))
    elif action in ('grant','revoke'): await prompt(q,state,action,'Введите ID пользователя и тариф через пробел. Например: <code>123456 basic</code>')
    elif action=='stats':
        values=[('Пользователи','users'),('Выданные доступы','access'),('Просмотры тарифов','views')]
        await screen(q,header('STATS')+'\n'.join(f'{label}: <b>{one("SELECT COUNT(*) AS n FROM "+table)["n"]}</b>' for label,table in values),kb(back('a:root')))
    elif action=='logs': await screen(q,header('LOG')+'\n'.join(esc(r['created'][:19]+' '+r['action']) for r in rows('SELECT * FROM events ORDER BY id DESC LIMIT 15')),kb(back('a:root')))
    elif action=='users': await prompt(q,state,'user','Введите числовой ID пользователя для просмотра.')
    elif action=='broadcast': await prompt(q,state,'broadcast','Отправьте текст рассылки. Перед отправкой потребуется подтверждение.')

@router.message(Command('cancel'))
async def cancel(m:Message,state:FSMContext):
    await state.clear()
    if m.from_user.id==OWNER: await admin_panel(m)

@router.message(Edit.value)
async def edit_value(m:Message,state:FSMContext,bot:Bot):
    if m.from_user.id!=OWNER: await state.clear(); return
    kind=(await state.get_data()).get('kind',''); value=(m.text or '').strip()
    try:
        if kind.startswith('edit:'):
            _,code,field=kind.split(':'); assert field in ('price','title','description','channel')
            if field=='price': value=int(value); assert 0<=value<=1000000
            elif field=='channel': assert int(value)<0; await bot.get_chat(int(value))
            else: assert 0<len(value)<= (40 if field=='title' else 700)
            write(f'UPDATE tariffs SET {field}=? WHERE code=?',value,code)
        elif kind.startswith('setting:'):
            key=kind.split(':')[1]
            if key=='banner': value=m.photo[-1].file_id if m.photo else ('' if value=='0' else value)
            elif key=='maintenance': assert value in ('0','1')
            elif key=='channel': assert value.startswith('@'); await bot.get_chat(value)
            elif key in ('chat','ads'): assert value.startswith('https://t.me/')
            else: assert 0<len(value)<=700
            write('UPDATE settings SET value=? WHERE key=?',value,key)
        elif kind in ('manager_add','manager_del'):
            import re
            assert re.fullmatch(r'@[A-Za-z0-9_]{5,32}',value)
            value=value.lower()
            if kind=='manager_add': write('INSERT OR IGNORE INTO managers VALUES (?)',value)
            else: write('DELETE FROM managers WHERE username=?',value)
        elif kind in ('grant','revoke'):
            uid,code=value.lower().split(); uid=int(uid)
            assert one('SELECT 1 FROM users WHERE id=?',uid) and one('SELECT 1 FROM tariffs WHERE code=?',code)
            if kind=='grant':
                write('INSERT OR IGNORE INTO access VALUES (?,?,?)',uid,code,now())
                try: await bot.send_message(uid,header('ACCESS')+'Вам выдан доступ. Откройте профиль.',reply_markup=kb([btn('Мой профиль','profile')]))
                except TelegramForbiddenError: pass
            else:
                t=one('SELECT channel FROM tariffs WHERE code=?',code)
                write('DELETE FROM access WHERE user_id=? AND code=?',uid,code)
                if t['channel']:
                    try:
                        await bot.ban_chat_member(int(t['channel']),uid); await bot.unban_chat_member(int(t['channel']),uid,only_if_banned=True)
                    except Exception: log.exception('Removal failed'); await m.answer('Право удалено из базы, но удаление из канала не подтверждено. Проверьте вручную.')
        elif kind=='user':
            r=one('SELECT * FROM users WHERE id=?',int(value)); assert r
            await m.answer(f"ID: {r['id']}\nИмя: {esc(r['name'])}\nUsername: {esc(r['username'])}\nРегистрация: {esc(r['joined'])}")
        elif kind=='broadcast':
            assert 0<len(value)<=3500
            await state.update_data(broadcast=value)
            await m.answer('Предпросмотр:\n\n'+esc(value),reply_markup=kb([btn('Подтвердить рассылку','send_broadcast')],back('a:root'))); return
        else: raise ValueError('unknown action')
    except Exception:
        log.exception('Invalid edit'); await m.answer('Не удалось сохранить. Проверьте формат и права бота, затем повторите.'); return
    audit(kind); await state.clear(); await m.answer('✓ Сохранено.'); await admin_panel(m)

@router.callback_query(F.data=='send_broadcast')
async def broadcast(q:CallbackQuery,state:FSMContext,bot:Bot):
    if q.from_user.id!=OWNER: await q.answer('Нет доступа'); return
    value=(await state.get_data()).get('broadcast'); await state.clear()
    if not value: await q.answer('Нет черновика'); return
    await q.answer('Рассылка началась'); sent=failed=0
    for r in rows('SELECT id FROM users WHERE blocked=0'):
        try:
            await bot.send_message(r['id'],esc(value)); sent+=1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after+1)
            try: await bot.send_message(r['id'],esc(value)); sent+=1
            except Exception: failed+=1
        except Exception: failed+=1
        await asyncio.sleep(.06)
    audit(f'broadcast sent={sent} failed={failed}'); await q.message.answer(f'Доставлено: {sent}. Ошибок: {failed}.')

async def main():
    if not TOKEN: raise RuntimeError('Set BOT_TOKEN in .env')
    init(); logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    log.info('PlayFunpay FIXED v2 | sqlite3 | database=%s', DB)
    bot=Bot(TOKEN,default=DefaultBotProperties(parse_mode=ParseMode.HTML)); dp=Dispatcher(); dp.include_router(router)
    try: await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types())
    finally: await bot.session.close()

if __name__=='__main__': asyncio.run(main())
