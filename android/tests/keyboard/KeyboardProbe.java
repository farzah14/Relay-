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
  final Object[] fixture=new Object[1];
  runOnMainSync(()->{try{
   ClassLoader loader=getTargetContext().getClassLoader();Class<?> a=Class.forName("com.relaydesktop.remote.MainActivity$Attempt",true,loader);
   Class<?> details=Class.forName("com.relaydesktop.remote.PairClient$Details",true,loader);Constructor<?> dc=details.getDeclaredConstructors()[0];dc.setAccessible(true);
   Object description=dc.newInstance("192.168.0.10:8443","0000000000000000","000000");
   Class<?> client=Class.forName("com.relaydesktop.remote.PairClient",true,loader);Constructor<?> cc=client.getDeclaredConstructor(details);cc.setAccessible(true);Object connection=cc.newInstance(description);
   Constructor<?> ctor=a.getDeclaredConstructors()[0];ctor.setAccessible(true);Object attempt=ctor.newInstance(connection,false);
   Class<?> layout=Class.forName("com.relaydesktop.remote.MainActivity$RemoteLayout",true,loader);Constructor<?> lc=layout.getDeclaredConstructors()[0];lc.setAccessible(true);
   Object remote=lc.newInstance(activity,attempt,"Keyboard test");set(attempt,"remote",remote);set(attempt,"busy",true);set(activity,"visible",true);
   Object panel=field(attempt,"controls");fixture[0]=panel;set(panel,"key","test-grant");set(panel,"canType",true);
   EditText draft=(EditText)field(panel,"draft");ArrayDeque<JSONObject> pending=(ArrayDeque<JSONObject>)field(panel,"pending");
   InputConnection input=draft.onCreateInputConnection(new EditorInfo());check(input!=null,"InputConnection missing");
   draft.setText("hello");pending.clear();input.performEditorAction(EditorInfo.IME_ACTION_SEND);check(draft.length()==0,"Send must clear local draft");onlyEnter(pending);
   pending.clear();draft.setText("next");check(pending.size()==1&&"next".equals(pending.peek().optString("text")),"New message must not delete previous message");
   pending.clear();input.commitText("\n",1);check(draft.length()==0,"IME newline must clear");onlyEnter(pending);
   draft.setText("hardware");pending.clear();draft.onKeyDown(KeyEvent.KEYCODE_ENTER,new KeyEvent(KeyEvent.ACTION_DOWN,KeyEvent.KEYCODE_ENTER));check(draft.length()==0,"Hardware Enter must clear");onlyEnter(pending);
   draft.setText("soft key");pending.clear();input.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN,KeyEvent.KEYCODE_ENTER));input.sendKeyEvent(new KeyEvent(KeyEvent.ACTION_UP,KeyEvent.KEYCODE_ENTER));onlyEnter(pending);check(draft.length()==0,"Soft key must clear");
   draft.setText("button");pending.clear();Method kb=panel.getClass().getDeclaredMethod("keyButton",String.class,String.class);kb.setAccessible(true);((Button)kb.invoke(panel,"Enter","Enter")).performClick();onlyEnter(pending);check(draft.length()==0,"App Enter must clear");
   draft.setText("keep");pending.clear();for(int i=0;i<32;i++)pending.add(new JSONObject().put("type","key").put("key","Left"));input.performEditorAction(EditorInfo.IME_ACTION_DONE);check("keep".contentEquals(draft.getText()),"Queue rejection must retain draft");
   Method capabilities=panel.getClass().getDeclaredMethod("updateKeyboardCapabilities",JSONObject.class);capabilities.setAccessible(true);
   Map<Button,String> keys=(Map<Button,String>)field(panel,"requiredKeys");Map<Button,String> shortcuts=(Map<Button,String>)field(panel,"requiredShortcuts");
   capabilities.invoke(panel,new JSONObject());
   for(Map.Entry<Button,String> entry:keys.entrySet())if("Tab".equals(entry.getValue()))check(!entry.getKey().isEnabled(),"Disable new keys on old companion");
   for(Button button:shortcuts.keySet())check(!button.isEnabled(),"Disable old companion shortcuts");
   JSONArray names=new JSONArray();for(String name:keys.values())names.put(name);
   JSONArray combinations=new JSONArray();for(String name:shortcuts.values())combinations.put(name);
   capabilities.invoke(panel,new JSONObject().put("keys",names).put("shortcuts",combinations));
   pending.clear();draft.setText("retain");pending.clear();
   for(Map.Entry<Button,String> entry:shortcuts.entrySet()){
    check(entry.getKey().isEnabled(),"Supported shortcut must be enabled");
    if("copy".equals(entry.getValue()))entry.getKey().performClick();
   }
   check(pending.size()==1&&"shortcut".equals(pending.peek().optString("type"))&&"copy".equals(pending.peek().optString("name")),"Shortcut wire action");check("retain".contentEquals(draft.getText()),"Shortcut must preserve draft");
   LinearLayout extra=(LinearLayout)field(panel,"extraKeys");Button more=(Button)field(panel,"moreKeys");
   more.performClick();check(extra.getVisibility()==View.VISIBLE,"More expands");more.performClick();check(extra.getVisibility()==View.GONE,"Less collapses");
   Method compact=panel.getClass().getDeclaredMethod("setCompactKeyboard",boolean.class,boolean.class);compact.setAccessible(true);compact.invoke(panel,true,true);
   GridLayout grid=(GridLayout)field(panel,"primaryKeys");check(grid.getVisibility()==View.VISIBLE,"Keys remain in fullscreen IME");
   for(Button button:keys.keySet()){
    if (!(button.getParent() instanceof View)) continue;
    View cell=(View)button.getParent();check(cell.getLayoutParams().height>=Math.round(48*activity.getResources().getDisplayMetrics().density),"48dp touch target");
    check(button.getLayoutParams().height<=Math.round(36*activity.getResources().getDisplayMetrics().density),"Compact visible key");
   }
   set(activity,"attempt",attempt);set(remote,"sharing",true);set(remote,"panel",2);
   Method select=remote.getClass().getDeclaredMethod("selectPanel",int.class);select.setAccessible(true);
   activity.setContentView((View)field(remote,"root"));select.invoke(remote,2);
   draft.setText("");pending.clear();
   Method feedback=panel.getClass().getDeclaredMethod("showFeedback",String.class);feedback.setAccessible(true);feedback.invoke(panel,"");
   draft.requestFocus();
   draft.postDelayed(()->((InputMethodManager)activity.getSystemService(Context.INPUT_METHOD_SERVICE)).showSoftInput(draft,InputMethodManager.SHOW_IMPLICIT),200);
  }catch(Throwable t){error[0]=t;}});
  if(error[0]!=null)throw new Exception(error[0]);
  waitForIdleSync();Thread.sleep(1000);
  android.graphics.Bitmap picture=getUiAutomation().takeScreenshot();
  try(java.io.FileOutputStream out=new java.io.FileOutputStream(new java.io.File(getTargetContext().getExternalFilesDir(null),"keyboard-portrait.png"))){picture.compress(android.graphics.Bitmap.CompressFormat.PNG,100,out);}picture.recycle();
  runOnMainSync(()->{try{((Button)field(fixture[0],"moreKeys")).performClick();}catch(Exception e){throw new RuntimeException(e);}activity.setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE);});
  Thread.sleep(3000);waitForIdleSync();
  runOnMainSync(()->{try{
   Object remote=field(field(fixture[0],"active"),"remote");Method place=remote.getClass().getDeclaredMethod("placePanel");place.setAccessible(true);place.invoke(remote);
   ((ScrollView)field(remote,"sheet")).smoothScrollTo(0,Math.round(150*activity.getResources().getDisplayMetrics().density));
  }catch(Exception e){throw new RuntimeException(e);}});
  Thread.sleep(500);waitForIdleSync();
  runOnMainSync(()->{try{
   Object remote=field(field(fixture[0],"active"),"remote");
   check((Boolean)field(remote,"ime"),"Landscape IME must be visible");
   check(((View)field(remote,"toolbar")).getVisibility()==View.GONE,"Landscape IME hides top bar");
   check(((View)field(remote,"actions")).getVisibility()==View.GONE,"Landscape IME hides bottom bar");
   check(((View)field(remote,"sheet")).getHeight()>=Math.round(48*activity.getResources().getDisplayMetrics().density),"Landscape keys retain a full touch row");
  }catch(Throwable t){error[0]=t;}});
  if(error[0]!=null)throw new Exception(error[0]);
  picture=getUiAutomation().takeScreenshot();
  try(java.io.FileOutputStream out=new java.io.FileOutputStream(new java.io.File(getTargetContext().getExternalFilesDir(null),"keyboard-landscape.png"))){picture.compress(android.graphics.Bitmap.CompressFormat.PNG,100,out);}picture.recycle();
  runOnMainSync(()->{try{
   EditText draft=(EditText)field(fixture[0],"draft");
   ((InputMethodManager)activity.getSystemService(Context.INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(draft.getWindowToken(),0);
  }catch(Exception e){throw new RuntimeException(e);}});
  Thread.sleep(1000);waitForIdleSync();
  runOnMainSync(()->{try{
   Object remote=field(field(fixture[0],"active"),"remote");
   check(!(Boolean)field(remote,"ime"),"IME closed");
   check(((View)field(remote,"toolbar")).getVisibility()==View.VISIBLE,"Top bar restores after IME");
   check(((View)field(remote,"actions")).getVisibility()==View.VISIBLE,"Bottom bar restores after IME");
  }catch(Throwable t){error[0]=t;}});
  if(error[0]!=null)throw new Exception(error[0]);
  result.putString("result","PASS: mobile Send/newline, hardware and soft Enter, app Enter, no remote Backspace, next message, queue rejection, compact keys, More, capability gating and shortcuts");finish(Activity.RESULT_OK,result);
 }catch(Throwable e){result.putString("error",e.toString());finish(Activity.RESULT_CANCELED,result);}}
}
