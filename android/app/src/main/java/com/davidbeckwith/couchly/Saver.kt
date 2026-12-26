package com.davidbeckwith.couchly

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException

/** Download and Share for a chat picture (long-press menu). Always the full-size file, not the
 *  shrunk copy on screen. Download needs no permission: MediaStore takes app files since Android 10. */
object Saver {
    /** Saves to Pictures/Couchly, where Photos and Files find it. Returns the file name. */
    suspend fun download(context: Context, src: String, url: String): String = withContext(Dispatchers.IO) {
        val bytes = Api.pictureBytes(url)
        val (mime, ext) = pictureType(bytes) ?: throw IOException("not a picture")
        val name = pictureName(src, ext)
        val cr = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, name)
            put(MediaStore.Images.Media.MIME_TYPE, mime)
            put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Couchly")
            put(MediaStore.Images.Media.IS_PENDING, 1)
        }
        val uri = cr.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("could not make the file")
        try {
            (cr.openOutputStream(uri) ?: throw IOException("could not write the file")).use { it.write(bytes) }
            cr.update(uri, ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            cr.delete(uri, null, null)
            throw e
        }
        name
    }

    /** Opens the share sheet with the picture (Messenger, Gmail, Drive...). */
    suspend fun share(context: Context, src: String, url: String) {
        val (file, mime) = withContext(Dispatchers.IO) {
            val bytes = Api.pictureBytes(url)
            val (mime, ext) = pictureType(bytes) ?: throw IOException("not a picture")
            val dir = File(context.cacheDir, "shared").apply { deleteRecursively(); mkdirs() }
            File(dir, pictureName(src, ext)).apply { writeBytes(bytes) } to mime
        }
        val uri = FileProvider.getUriForFile(context, context.packageName + ".files", file)
        val send = Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        context.startActivity(Intent.createChooser(send, null))
    }
}

/** (mime type, file extension) from the first bytes of the file, or null if it is no picture we know. */
fun pictureType(b: ByteArray): Pair<String, String>? {
    fun at(i: Int, vararg v: Int) = b.size >= i + v.size && v.indices.all { b[i + it] == v[it].toByte() }
    return when {
        at(0, 0x89, 0x50, 0x4E, 0x47) -> "image/png" to "png"
        at(0, 0xFF, 0xD8, 0xFF) -> "image/jpeg" to "jpg"
        at(0, 0x47, 0x49, 0x46, 0x38) -> "image/gif" to "gif"
        at(0, 0x52, 0x49, 0x46, 0x46) && at(8, 0x57, 0x45, 0x42, 0x50) -> "image/webp" to "webp"
        else -> null
    }
}

/** A file name from the picture's path or URL: last part, query dropped, odd characters
 *  replaced, extension set from the real file type. */
fun pictureName(src: String, ext: String): String {
    val last = src.substringBefore('?').substringBefore('#').trimEnd('/').substringAfterLast('/')
    val stem = last.substringBeforeLast('.').replace(Regex("[^A-Za-z0-9._-]+"), "-").trim('-', '.').take(80)
    return stem.ifEmpty { "picture" } + "." + ext
}
