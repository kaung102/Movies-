package com.myanmar.dubbing
import android.app.Activity
import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.webkit.CookieManager
import android.webkit.DownloadListener
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
class MainActivity : Activity() {
 private var fileCallback: ValueCallback<Array<Uri>>? = null
 private val pickVideo = 4102
 @Suppress("SetJavaScriptEnabled") override fun onCreate(savedInstanceState: Bundle?) {
  super.onCreate(savedInstanceState)
  val web=WebView(this); web.settings.javaScriptEnabled=true; web.settings.domStorageEnabled=true; web.settings.allowFileAccess=true; web.settings.allowContentAccess=true; web.settings.allowFileAccessFromFileURLs=true; web.settings.allowUniversalAccessFromFileURLs=true; web.webViewClient=WebViewClient()
  web.webChromeClient=object:WebChromeClient(){ override fun onShowFileChooser(webView:WebView?, callback:ValueCallback<Array<Uri>>?, params:FileChooserParams?):Boolean { fileCallback?.onReceiveValue(null); fileCallback=callback; val i=Intent(Intent.ACTION_GET_CONTENT).apply{type="*/*";addCategory(Intent.CATEGORY_OPENABLE)};startActivityForResult(Intent.createChooser(i,"ဗီဒီယို သို့မဟုတ် အသံဖိုင်ရွေးပါ"),pickVideo);return true } }
  web.setDownloadListener(DownloadListener{url,userAgent,_,mimeType,_-> try { val req=DownloadManager.Request(Uri.parse(url));req.setMimeType(mimeType?: "video/mp4");req.addRequestHeader("User-Agent",userAgent);CookieManager.getInstance().getCookie(url)?.let{req.addRequestHeader("Cookie",it)};req.setTitle("Myanmar_Recap.mp4");req.setDescription("မြန်မာအသံပါသော ဗီဒီယို");req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS,"Myanmar_Recap.mp4");(getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager).enqueue(req);Toast.makeText(this,"ဒေါင်းလုဒ် စတင်ပါပြီ။",Toast.LENGTH_LONG).show() } catch(e:Exception){Toast.makeText(this,"ဒေါင်းလုဒ် မအောင်မြင်ပါ: ${e.message}",Toast.LENGTH_LONG).show()} })
  setContentView(web);web.loadUrl("file:///android_asset/index.html")
 }
 @Deprecated("Deprecated API retained for WebView file chooser compatibility") override fun onActivityResult(requestCode:Int,resultCode:Int,data:Intent?){super.onActivityResult(requestCode,resultCode,data);if(requestCode==pickVideo){val result=if(resultCode==RESULT_OK&&data?.data!=null) arrayOf(data.data!!) else null;fileCallback?.onReceiveValue(result);fileCallback=null}}
 override fun onDestroy(){fileCallback?.onReceiveValue(null);fileCallback=null;super.onDestroy()}
}