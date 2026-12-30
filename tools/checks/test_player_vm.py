"""The n transform of a string-table player, run under js2py.

Player 05692067 (2026-12) moved every string into one table, keyed most
reads through ``table[e^K]`` with ``e`` worked out at run time, and made the
n transform one branch of a dispatcher. lib/player_vm.py finds it by running
it. The real player is 3 MB and changes weekly, so this builds a small one
with the same shape and every trap that was hit on the real one:

- a dispatcher whose branch is picked by ``a``, with a decoy branch that also
  calls the url's ``set`` -- for a different key, which must not be taken;
- helpers that are referenced as *values* in an array, not called by name;
- a ``typeof`` sentinel that bails silently when it is not loaded;
- an alphabet built by ``for(;++f<91;){switch(f){case 70:continue;...}}`` --
  js2py turned that ``continue`` into a restart of the switch and hung;
- an array index written as ``new Date("...+07:15")/K`` -- js2py could not
  parse a date with an offset;
- a rotate written as ``h.splice(-k).reverse().forEach(unshift)`` -- js2py's
  one-argument splice removed nothing;
- a helper reached only inside ``try{...}finally{...}`` whose finally throws
  when the helper has not run -- player 4478f82b's interpreter: the
  ReferenceError that would have named it is replaced on the way out by
  "'number' is not a function", the transform bails, and nothing says what
  to load.

The expected answer is worked out in Python, independently of any engine,
so a wrong translation fails here rather than as a 403 on a box. Also covers
the js2py corrections one by one, and the fresh-module retry nsig falls back
on when Kodi has torn the modules down.
"""
import os, sys, signal
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
import warnings; warnings.filterwarnings("ignore")
from lib import kodiutils, nsig, player_vm
kodiutils.log = lambda message, *a, **k: None
nsig._keep = lambda js, player_id: None
kodiutils.read_json = lambda name, default=None: default
kodiutils.write_json = lambda name, value: None

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    print("%-58s %s" % (name, "ok" if ok else "FAIL: got %r, want %r" % (got, want)))
    if not ok:
        fails += 1


def _alarm(*args):
    raise TimeoutError("hung")


signal.signal(signal.SIGALRM, _alarm)

TABLE = ["prototype", "call", "split", "join", "n", "set", "undefined",
         "length", "splice", "push", "reverse", "unshift", "forEach",
         "fromCharCode", "-Zq9_w8_"]
T = {name: i for i, name in enumerate(TABLE)}
E = 1000          # the dispatcher's key, b ^ a
F_T = 2000        # the transform's own key
E_R = 2780        # the swap helper's key


def k(key, name):
    """The constant that reads TABLE[name] through table[key ^ K]."""
    return key ^ T[name]


PLAYER = r"""var _yt_player={};(function(g){var window=this;
var Xa=7;
var T='%(table)s'.split(";");
Rt=function(a,b,c,d){var e=b^a;if(a===1){var t=d[0];c=c%%d[T[e^%(r_len)d]];d[0]=d[c];d[c]=t}return d};
Ha=function(a,b){return Rt[T[1]](this,1,%(r_b)d,a,b)};
Tr=function(a,b,c){var f=b^a;if(a===3){if(typeof Xa===T[f^%(t_undef)d])return c;
var h=c[T[f^%(t_split)d]](""),A=[],q=64;
try{for(;++q<91;){switch(q){case 70:continue;case 80:q=81}A[T[f^%(t_push)d]](String[T[f^%(t_fcc)d]](q))}
for(var i=0;i<h[T[f^%(t_len)d]];i++)h[i]=A[(h[i].charCodeAt(0)+i)%%A[T[f^%(t_len)d]]];
var r=[1,2,3,4,5][new Date("1970-01-01T07:16:00.000+07:15")/60000];
h[T[f^%(t_splice)d]](-r)[T[f^%(t_rev)d]]()[T[f^%(t_each)d]](function(l){h[T[f^%(t_unshift)d]](l)});
var l=[Ha,h,3];(0,l[0])(l[2],l[1]);var box=[0];try{Fz(box)}finally{if(box[0]!==1)(0,box[0])()}}catch(z){return T[14]+c}
return h[T[f^%(t_join)d]]("")}};
Dq=function(a,b,c,d){var e=b^a,f,h;(a&114)==a&&d[T[e^%(d_set)d]](T[e^%(d_undef)d],c);
(a|88)==a&&(f=Tr(3,e^%(d_tr)d,c),d[T[e^%(d_set)d]](T[e^%(d_n)d],f),h=[]);return h};
Fz=function(b){b[0]=1};
Dc=function(a,b,c){var f=b^a;if(a===25)return decodeURIComponent(c)};
Ec=function(a,b,c){var f=b^a;if(a===34)return encodeURIComponent(c)};
Sx=function(a,b,c){var f=b^a;if(a===9){var h=c[T[2]]("");h[T[10]]();var t=h[0];h[0]=h[2];h[2]=t;return h[T[3]]("")}};
Fu=function(h){var l={set:function(){}};if(h.s){var m=l,n=h.sp,p=Sx(9,1545,Dc(25,7487,h.s));m[T[5]](n,Ec(34,6447,p))}return l};
Uu=function(c){var f=5,h;(h=c[T[f^%(u_j)d]][T[f^%(u_n)d]]||null)&&(h=Dq(f^77,f^%(u_k)d,h,c));return h};
})(_yt_player);
""" % {
    "table": ";".join(TABLE),
    "r_len": k(E_R, "length"), "r_b": E_R ^ 1,
    "t_undef": k(F_T, "undefined"), "t_split": k(F_T, "split"),
    "t_push": k(F_T, "push"), "t_fcc": k(F_T, "fromCharCode"),
    "t_len": k(F_T, "length"), "t_splice": k(F_T, "splice"),
    "t_rev": k(F_T, "reverse"), "t_each": k(F_T, "forEach"),
    "t_unshift": k(F_T, "unshift"), "t_join": k(F_T, "join"),
    "d_set": k(E, "set"), "d_undef": k(E, "undefined"), "d_n": k(E, "n"),
    "d_tr": E ^ F_T ^ 3,
    "u_j": 5 ^ T["prototype"], "u_n": 5 ^ T["n"], "u_k": 77 ^ E,
}


def expected(value):
    """The same transform, in Python."""
    alphabet, q = [], 64
    while True:
        q += 1
        if not q < 91:
            break
        if q == 70:
            continue
        if q == 80:
            q = 81
        alphabet.append(chr(q))
    h = [alphabet[(ord(ch) + i) % len(alphabet)] for i, ch in enumerate(value)]
    r = [1, 2, 3, 4, 5][60000 // 60000]          # 07:16 at +07:15 is 60 s
    h = h[-r:] + h[:-r]                          # splice(-r), reverse, unshift
    c = 3 % len(h)
    h[0], h[c] = h[c], h[0]
    return "".join(h)


# Player e03ac44d (2026-12-30): the site one dispatcher deeper. It names the
# branch outright -- Dq(88, ...) -- and keys the call with Ue's own key ``e``,
# which only Ue's callers fix: one through a key that cancels, one with two
# plain numbers. The plain call is a decoy whose key reaches the wrong
# entries of the table.
UE = 3000
NESTED = PLAYER.replace(
    PLAYER[PLAYER.index("Uu=function"):PLAYER.index("})(_yt_player);")],
    "Ue=function(a,b,c,d){var e=b^a,h;if(a-6<19){"
    "(h=c[T[e^%d]][T[e^%d]]||null)&&(h=Dq(88,e^%d,h,c))}return h};\n"
    "Vv=function(c){var f=9;return Ue(f^123,f^%d,c)};\n"
    "Ww=function(c){return Ue(12,8252,c)};\n"
    % (UE ^ T["prototype"], UE ^ T["n"], UE ^ 88 ^ E, 123 ^ UE))
check("(the nested player has no site the old shape matches)",
      [k for k in (player_vm._keys(found.group("args"))
                   for found in player_vm._N_SITE.finditer(NESTED)) if k], [])
for value in ("abcdefgh", "UQpyO2dm0XQSunbyNa"):
    signal.alarm(60)
    try:
        got = player_vm.solve_n(NESTED, value, "synthetic-nested")
    except TimeoutError:
        got = "HUNG"
    except Exception as exc:
        got = "ERROR %s" % str(exc)[:80]
    finally:
        signal.alarm(0)
    check("player_vm solves %s one dispatcher deeper" % value, got,
          expected(value))


# -- the synthetic player --------------------------------------------------
for value in ("abcdefgh", "UQpyO2dm0XQSunbyNa"):
    want = expected(value)
    signal.alarm(60)
    try:
        got = player_vm.solve_n(PLAYER, value, "synthetic")
    except TimeoutError:
        got = "HUNG"
    except Exception as exc:
        got = "ERROR %s" % str(exc)[:80]
    finally:
        signal.alarm(0)
    check("player_vm solves %s" % value, got, want)

solver = player_vm._SOLVERS["synthetic"]
check("the n branch was found, not the decoy", solver.recipe[0], "Dq")
check("a satisfies (a|88)==a", (solver.recipe[1] | 88) == solver.recipe[1], True)
check("the sentinel was loaded", "Xa" in solver.vm.loaded, True)
check("what ran was loaded, and the helper the finally hid",
      sorted(solver.vm.loaded), ["Dq", "Fz", "Ha", "Rt", "Tr", "Xa"])

# -- the url signature ------------------------------------------------------
def expected_signature(scrambled):
    from urllib.parse import unquote
    h = list(unquote(scrambled))[::-1]
    h[0], h[2] = h[2], h[0]
    return "".join(h)


from lib import cipher
check("the signature site is read",
      player_vm.signature_expression(PLAYER),
      "Ec(34,6447,(Sx(9,1545,Dc(25,7487,__s))))")
signer = cipher.transform(PLAYER, "synthetic")
check("a string-table player's signature is run, not read", callable(signer), True)
for scrambled in ("AB%3DCDEF==", "0123456789abcdef"):
    check("signature of %s" % scrambled, signer(scrambled),
          expected_signature(scrambled))
check("resolve writes it into sp, encoded once",
      cipher.resolve("s=AB%253DCDEF%3D%3D&sp=sig&url=https%3A%2F%2Fx%2Fv%3Fid%3D1",
                     signer),
      "https://x/v?id=1&sig=" + __import__("urllib.parse").parse.quote(
          expected_signature("AB%3DCDEF=="), safe=""))

# -- through nsig.solve: no set("n",...) here, so it must route to js2py ----
nsig._MEMO.clear()
check("nsig.solve routes a string-table player to js2py",
      nsig.solve(PLAYER, "abcdefgh", "synthetic-2"), expected("abcdefgh"))

# -- the fresh-module retry ------------------------------------------------
check("the retry on fresh modules gives the same answer",
      nsig._reimported_solve(PLAYER, "abcdefgh"), expected("abcdefgh"))

# -- the js2py corrections, one by one ------------------------------------
# After the player, not before: js2py's built-in prototypes are shared by
# every context, so running FIXES_JS here first would correct splice for the
# solver too and hide a solver that forgot to load it.
from lib import js2py_fixes
js2py_fixes.apply()
import js2py
context = js2py.EvalJs()
context.execute(js2py_fixes.FIXES_JS)


def js(setup, expression):
    signal.alarm(10)
    try:
        context.execute(setup + "PyJsEvalResult=(%s);" % expression)
        return context["PyJsEvalResult"]
    except TimeoutError:
        return "HUNG"
    except Exception as exc:  # js2py raises JsException
        return "ERROR %s" % str(exc)[:80]
    finally:
        signal.alarm(0)


check("one-argument splice removes to the end",
      js("var d=[1,2,3,4,5];", "d.splice(-2).length+':'+d.length"), "2:3")
check("continue inside a switch, no update clause",
      js("var f=0,h=[];for(;++f<6;){switch(f){case 3:continue;}h.push(f)}",
         "h.join(',')"), "1,2,4,5")
check("continue after a fall-through",
      js("var f=0,h=[];for(;++f<8;){switch(f){case 2:f=4;case 9:continue;"
         "case 6:f=7}h.push(f)}", "h.join(',')"), "1,5,7")
check("continue in a switch nested in a switch",
      js("var h=[];for(var i=0;i<4;i++){switch(i%2){case 0:switch(i){case 2:"
         "continue;}h.push('e'+i);break;default:h.push('o'+i)}h.push('|')}",
         "h.join('')"), "e0|o1|o3|")
check("labelled continue still crosses the switch",
      js("var h=[];o:for(var i=0;i<3;i++){for(var j=0;j<3;j++){switch(j){"
         "case 1:continue o}h.push(''+i+j)}}", "h.join(',')"), "00,10,20")
check("a date with an offset",
      js("", 'new Date("1969-12-31T17:45:09.000-06:15")/1000'), 9)
check("a date with Z", js("", 'new Date("1970-01-01T00:00:16.000Z")/1000'), 16)

print("failures:", fails)
sys.exit(1 if fails else 0)
