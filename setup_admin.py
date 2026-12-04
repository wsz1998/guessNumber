import app, secrets, sys
from pathlib import Path
# Run offline after stopping service, leaving existing credentials intact.
app.initialize()
with app.transaction() as db:
    if db.execute('select 1 from users where name=?',(app.ADMIN,)).fetchone():
        print('ADMIN_EXISTS')
    else:
        pwd=secrets.token_urlsafe(20)
        Path(sys.argv[1]).write_text('wsz1998\n'+pwd+'\n')
        salt=secrets.token_bytes(16)
        db.execute('insert into users(name,salt,hash,avatar) values(?,?,?,?)',(app.ADMIN,salt,app.digest(pwd,salt),'🦊'))
        print('ADMIN_CREATED')
