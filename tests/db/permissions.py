import subprocess, json
A,R,O,R2,O2='a','b','c','d','e'
U=lambda c:f"00000000-0000-0000-0000-00000000000{c}"
def q(sql, who=None, svc=False):
    pre="begin; "
    if svc: pre+="set local role service_role; set local request.jwt.claims='{\"role\":\"service_role\"}'; "
    elif who: pre+=f"set local role authenticated; set local request.jwt.claim.sub='{U(who)}'; "
    r=subprocess.run(["su","postgres","-c",f"psql -q -tA -d nf -v ON_ERROR_STOP=1"],input=pre+sql+"; commit;",capture_output=True,text=True)
    return (r.stdout.strip(), r.stderr.strip().split("\n")[0] if r.returncode else "")
def check(name, res, want_err=None, want_out=None):
    out,err=res
    ok=(want_err in err) if want_err else (not err and (want_out is None or out==want_out))
    print(("PASS" if ok else "FAIL"), name, "|", out[:80], err[:120])
sq=lambda a,b,c,d:f'{{"type":"Polygon","coordinates":[[[{a},{b}],[{c},{b}],[{c},{d}],[{a},{d}],[{a},{b}]]]}}'
check("load bounds as service", q(f"select load_province('Chiang Rai','เชียงราย','{sq(99.5,19.5,100.6,20.5)}'); select load_province('Phayao','พะเยา','{sq(99.6,18.8,100.6,19.5)}')", svc=True))
check("officer cannot load bounds", q(f"select load_province('X','x','{sq(1,1,2,2)}')",O), "admin only")
check("refresh provinces (admin)", q("select refresh_plot_provinces()",A), want_out="1")
check("researcher res assigned Chiang Rai by admin", q(f"select admin_set_provinces('{U(R)}', array['Chiang Rai'])",A))
check("res2 assigned Phayao", q(f"select admin_set_provinces('{U(R2)}', array['Phayao'])",A))
check("officer cannot assign", q(f"select admin_set_provinces('{U(O)}', array['Phayao'])",O), "admin only")
# inserts
check("officer inserts (status forced pending, province auto)", q(f"insert into field_plots(id,user_id,lat,lon,status,review_status,province) values ('p1','{U(O)}',19.9,99.9,'burned','approved','Phayao'); select review_status||'/'||province from field_plots where id='p1'",O), want_out="pending/Chiang Rai")
check("duplicate same day ~20 m blocked", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('p2','{U(O)}',19.90015,99.90015,'burned')",O), "DUPLICATE_POINT")
check("same id resend ignored", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('p1','{U(O)}',19.9,99.9,'burned') on conflict (id) do nothing",O))
check("100 m away allowed", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('p3','{U(O)}',19.901,99.9,'burned')",O))
check("cannot insert as someone else", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('p4','{U(O2)}',19.95,99.95,'burned')",O), "row-level security")
check("other officer cannot see p1", q("select count(*) from field_plots where id='p1'",O2), want_out="0")
check("other officer cannot edit p1", q("update field_plots set note='x' where id='p1' returning id",O2), want_out="")
check("Phayao researcher cannot see p1", q("select count(*) from field_plots where id='p1'",R2), want_out="0")
check("Chiang Rai researcher sees p1", q("select count(*) from field_plots where id='p1'",R), want_out="1")
check("owner cannot approve own", q("update field_plots set review_status='approved' where id='p1'",O), "REVIEW_NOT_ALLOWED")
check("owner edits pending", q("update field_plots set note='fixed' where id='p1' returning note",O), want_out="fixed")
check("researcher rejects p3", q("update field_plots set review_status='rejected', review_note='no photo' where id='p3' returning reviewed_by",R), want_out=U(R))
check("owner edits rejected -> pending again", q("update field_plots set note='photo added' where id='p3' returning review_status",O), want_out="pending")
check("researcher approves p1", q("update field_plots set review_status='approved' where id='p1' returning review_status",R), want_out="approved")
check("owner cannot edit approved", q("update field_plots set note='late' where id='p1' returning id",O), want_out="")
check("owner cannot delete approved", q("update field_plots set deleted_at=now() where id='p1' returning id",O), want_out="")
check("researcher may edit approved", q("update field_plots set note='checked' where id='p1' returning review_status",R), want_out="approved")
check("researcher record in own province", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('r1','{U(R)}',20.1,100.1,'burned')",R))
check("researcher cannot approve own record", q("update field_plots set review_status='approved' where id='r1'",R), "OWN_RECORD_REVIEW")
check("admin approves it", q("update field_plots set review_status='approved' where id='r1' returning review_status",A), want_out="approved")
check("Phayao researcher cannot approve Chiang Rai", q("update field_plots set review_status='approved' where id='p3' returning id",R2), want_out="")
check("outside all provinces: only admin", q(f"insert into field_plots(id,user_id,lat,lon,status) values ('x1','{U(O)}',16.0,101.0,'burned'); select coalesce(province,'NULL') from field_plots where id='x1'",O), want_out="NULL")
check("researcher cannot see outside", q("select count(*) from field_plots where id='x1'",R), want_out="0")
check("admin sees all", q("select count(*) from field_plots",A), want_out="5")
check("history: researcher sees own-province history", q("select count(*)>0 from field_plot_history where plot_id='p1'",R), want_out="t")
check("history: officer none", q("select count(*) from field_plot_history",O), want_out="0")
check("service import stays approved", q(f"insert into field_plots(id,user_id,lat,lon,status,review_status) values ('imp1','{U(R)}',19.2,100.0,'burned','approved'); select review_status||'/'||province from field_plots where id='imp1'", svc=True), want_out="approved/Phayao")
check("photos: officer reads own folder", q(f"insert into storage.objects(bucket_id,name) values ('field-photos','{U(O)}/p1.jpg'); update field_plots set photos=array['{U(O)}/p1.jpg'] where id='p1'", svc=True))
check("photo visible to Chiang Rai researcher", q("select count(*) from storage.objects",R), want_out="1")
check("photo hidden from Phayao researcher", q("select count(*) from storage.objects",R2), want_out="0")
check("photo hidden from other officer", q("select count(*) from storage.objects",O2), want_out="0")
check("future date refused", q(f"insert into field_plots(id,user_id,lat,lon,status,observed_at) values ('f1','{U(O)}',19.7,99.7,'burned',now()+interval '2 days')",O), "FUTURE_DATE")
check("late entry (20 days ago) accepted as pending", q(f"insert into field_plots(id,user_id,lat,lon,status,observed_at) values ('l1','{U(O)}',19.7,99.7,'burned',now()-interval '20 days'); select review_status from field_plots where id='l1'",O), want_out="pending")
