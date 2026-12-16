// Local-only viewer. All data and assets live beside this file.
import { createServer } from 'node:http'
import { createHash } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import { dirname, extname, isAbsolute, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const host = '127.0.0.1'
const [first, second] = process.argv.slice(2)
const port = Number((first === '--port' ? second : first) ?? process.env.PORT ?? 8786)
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  console.error('Usage: node server.mjs [--port] <1..65535>')
  process.exit(1)
}
const app = 'lfm3-omni-2b-visual'
const instance = createHash('sha256').update(process.platform === 'win32' ? root.toLowerCase() : root).digest('hex')
const types = {
  '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.html': 'text/html; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.txt': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf'
}
const server = createServer(async (req,res) => {
  const send = (status, message, type='text/plain; charset=utf-8') => {
    res.writeHead(status, {'Content-Type':type})
    res.end(message)
  }
  res.setHeader('Cache-Control','no-store, max-age=0')
  res.setHeader('X-Content-Type-Options','nosniff')
  res.setHeader('Referrer-Policy','no-referrer')
  if (!['GET','HEAD'].includes(req.method)) {
    res.setHeader('Allow','GET, HEAD')
    return send(405,'Method not allowed')
  }
  let path
  try { path = decodeURIComponent(req.url.split('?')[0]) }
  catch { return send(400,'Bad path') }
  if (path === '/health') {
    return send(200,JSON.stringify({app,instance,pid:process.pid,port,ok:true}),'application/json; charset=utf-8')
  }
  if (path === '/') path = '/index.html'
  const parts = path.split('/')
  if (parts.shift() !== '' || parts.some(p=>!/^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(p) || p.endsWith('.'))) {
    return send(404,'Not found')
  }
  const allowed = path === '/index.html' || (parts.length > 1 && ['src','public'].includes(parts[0]))
  const mime = types[extname(path).toLowerCase()]
  if (!allowed || !mime) return send(404,'Not found')
  try {
    // Check actual targets too, including directory junctions on Windows.
    const file = await realpath(resolve(root,...parts))
    const local = relative(root,file)
    if (isAbsolute(local) || local.split(sep).join('/') !== parts.join('/')) return send(404,'Not found')
    const info = await stat(file)
    if (!info.isFile()) return send(404,'Not found')
    res.writeHead(200,{'Content-Type':mime,'Content-Length':info.size})
    if (req.method === 'HEAD') return res.end()
    const body = createReadStream(file)
    body.on('error',err=>res.destroy(err))
    res.on('close',()=>body.destroy())
    body.pipe(res)
  } catch { return send(404,'Not found') }
})
server.on('error',err=>{
  console.error('Cannot start '+app+' on '+host+':'+port, err.code)
  process.exitCode = 1
})
server.listen(port,host,()=>console.log('Visualizer: http://'+host+':'+port+'/'))
