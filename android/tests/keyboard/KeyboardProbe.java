package relay.test;
import android.app.*;import android.os.*;import android.content.*;import android.widget.*;import android.view.*;import android.view.inputmethod.*;
import java.lang.reflect.*;import java.util.*;import org.json.*;
public class KeyboardProbe extends Instrumentation {
 Object field(Object o,String n)throws Exception{Field f=o.getClass().getDeclaredField(n);f.setAccessible(true);return f.get(o);}
 void set(Object o,String n,Object v)throws Exception{Field f=o.getClass().getDeclaredField(n);f.setAccessible(true);f.set(o,v);}
 void check(boolean v,String message){if(!v)throw new AssertionError(message);}
 void onlyEnter(ArrayDeque<JSONObject> pending){check(pending.size()==1,"Exactly one input expected");JSONObject e=pending.peek();check("key".equals(e.optString("type"))&&"Enter".equals(e.optString("key")),"Expected Enter, no deletion");}
 public void onCreate(Bundle b){start();}
 public void onStart(){Bundle result=new Bundle();try{
  Activity activity=startActivitySync(getTargetContext().getPackageManager().getLaunchIntentForPackage("com.relaydesktop.remote.preview").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
  final Throwable[] error=new Throwable[1];
  runOnMainSync(()->{try{
   ClassLoader loader=getTargetContext().getClassLoader();Class<?> a=Class.forName("com.relaydesktop.remote.MainActivity$Attempt",true,loader);
   Constructor<?> ctor=a.getDeclaredConstructors()[0];ctor.setAccessible(true);Object attempt=ctor.newInstance(null,false);
   Class<?> layout=Class.forName("com.relaydesktop.remote.MainActivity$RemoteLayout",true,loader);Constructor<?> lc=layout.getDeclaredConstructors()[0];lc.setAccessible(true);
   Object remote=lc.newInstance(activity,attempt,"Keyboard test");set(attempt,"remote",remote);set(attempt,"busy",true);set(activity,"visible",true);
   Object panel=field(attempt,"controls");set(panel,"key","test-grant");set(panel,"canType",true);
   EditText draft=(EditText)field(panel,"draft");ArrayDeque<JSONObject> pending=(ArrayDeque<JSONObject>)field(panel,"pending");
   InputConnection input=draft.onCreateInputConnection(new EditorInfo());check(input!=null,"InputConnection missing");
   draft.setText("hello");pending.clear();input.performEditorAction(EditorInfo.IME_ACTION_SEND);check(draft.length()==0,"Send must clear local draft");onlyEnter(pending);
   pending.clear();draft.setText("next");check(pending.size()==1&&"next".equals(pending.peek().optString("text")),"New message must not delete previous message");
   pending.clear();input.commitText("\n",1);check(draft.length()==0,"IME newline must clear");onlyEnter(pending);
   draft.setText("hardware");pending.clear();draft.onKeyDown(KeyEvent.KEYCODE_ENTER,new KeyEvent(KeyEvent.ACTION_DOWN,KeyEvent.KEYCODE_ENTER));check(draft.length()==0,"Hardware Enter must clear");onlyEnter(pending);
   draft.setText("soft key");pending.clear();input.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN,KeyEvent.KEYCODE_ENTER));input.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_UP,KeyEvent.KEYCODE_ENTER));onlyEnter(pending);check(draft.length()==0,"Soft key must clear");
   draft.setText("button");pending.clear();Method kb=panel.getClass().getDeclaredMethod("keyButton",String.class,String.class);kb.setAccessible(true);((Button)kb.invoke(panel,"Enter","Enter")).performClick();onlyEnter(pending);check(draft.length()==0,"App Enter must clear");
   draft.setText("keep");pending.clear();for(int i=0;i<32;i++)pending.add(new JSONObject().put("type","key").put("key","Left"));input.performEditorAction(EditorInfo.IME_ACTION_DONE);check("keep".contentEquals(draft.getText()),"Queue rejection must retain draft");
  }catch(Throwable t){error[0]=t;}});
  if(error[0]!=null)throw new Exception(error[0]);
  result.putString("result","PASS: mobile Send/newline, hardware and soft Enter, app Enter, no remote Backspace, next message, queue rejection");finish(Activity.RESULT_OK,result);
 }catch(Throwable e){result.putString("error",e.toString());finish(Activity.RESULT_CANCELED,result);}}
}
